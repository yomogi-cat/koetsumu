"""LLM 失敗時の平易なエラー応答（設計書 §13）。"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from interview_trainer.agent.orchestrator import Orchestrator
from interview_trainer.llm import LLMError
from interview_trainer.schemas import (
    Evaluation,
    EvaluationAxis,
    FrameKind,
    Question,
    Theme,
)
from interview_trainer.store import SessionStore


def _ok_structured(schema: type[BaseModel]) -> BaseModel:
    if schema is Theme:
        return Theme(id="t", label="テーマ", aim="狙い")
    if schema is Question:
        return Question(text="質問です。", evaluation_dimensions=["具体性"])
    if schema is Evaluation:
        return Evaluation(
            axes=[
                EvaluationAxis(
                    name="具体性", frame=FrameKind.EXPRESSION, achieved=True, comment="ok"
                )
            ],
            weak_pattern_labels=[],
            needs_followup=False,
            next_layer=None,
            followup_question=None,
        )
    raise AssertionError(schema)


class StartFailLLM:
    """テーマ生成（generate_structured）が必ず LLMError。"""

    def generate_structured(
        self, *, system: str, prompt: str, schema: type[BaseModel]
    ) -> BaseModel:
        raise LLMError("boom")

    def stream_text(self, *, system: str, prompt: str) -> Iterator[str]:
        yield ""


class FeedbackFailLLM:
    """構造化出力は成功するが、フィードバックの stream_text が LLMError。"""

    def generate_structured(
        self, *, system: str, prompt: str, schema: type[BaseModel]
    ) -> BaseModel:
        return _ok_structured(schema)

    def stream_text(self, *, system: str, prompt: str) -> Iterator[str]:
        raise LLMError("boom")


@pytest.fixture
def client_factory(required_env: None, tmp_path: Path) -> Iterator[Callable[[object], TestClient]]:
    from interview_trainer.api.sessions import get_orchestrator
    from interview_trainer.main import app

    def make(llm: object) -> TestClient:
        orchestrator = Orchestrator(
            llm=llm,  # type: ignore[arg-type]
            store=SessionStore(str(tmp_path / "err.db")),
            max_turns=2,
        )
        app.dependency_overrides[get_orchestrator] = lambda: orchestrator
        return TestClient(app)

    try:
        yield make
    finally:
        app.dependency_overrides.clear()


def test_create_session_llm_error_returns_502(
    client_factory: Callable[[object], TestClient],
) -> None:
    client = client_factory(StartFailLLM())
    res = client.post(
        "/api/sessions",
        json={"job_category": "エンジニア", "interview_stage": "first"},
    )
    assert res.status_code == 502
    assert "AI の応答生成に失敗" in res.json()["detail"]


def test_feedback_llm_error_emits_sse_error_event(
    client_factory: Callable[[object], TestClient],
) -> None:
    client = client_factory(FeedbackFailLLM())
    sid = client.post(
        "/api/sessions",
        json={"job_category": "エンジニア", "interview_stage": "first"},
    ).json()["session_id"]
    # 深掘りなしでフィードバックへ。
    ans = client.post(
        f"/api/sessions/{sid}/answer",
        json={"turn_idx": 0, "transcript": "回答です。"},
    ).json()
    assert ans["next"] == "feedback"

    res = client.post(f"/api/sessions/{sid}/feedback", json={"turn_idx": 0})
    assert res.status_code == 200
    assert "event: error" in res.text
    assert "AI の応答生成に失敗" in res.text
