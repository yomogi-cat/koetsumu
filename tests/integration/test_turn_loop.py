"""1ターン〜サマリの状態遷移と DB 書き込み（ASR/LLM モック、設計書 §14）。

テキスト入力で「開始 → 質問 → 回答 → 評価 → 深掘り → フィードバック → サマリ」を
REST/SSE 経由で一周させる。LLM は schema ごとに固定値を返す偽実装に置き換える。
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from interview_trainer.agent.orchestrator import Orchestrator
from interview_trainer.schemas import (
    Evaluation,
    EvaluationAxis,
    FollowupLayer,
    FrameKind,
    Question,
    Theme,
)
from interview_trainer.store import SessionStore


def _eval(*, needs_followup: bool, followup_question: str | None) -> Evaluation:
    return Evaluation(
        axes=[
            EvaluationAxis(name="具体性", frame=FrameKind.EXPRESSION, achieved=True, comment="ok")
        ],
        weak_pattern_labels=[],
        needs_followup=needs_followup,
        next_layer=FollowupLayer.CORE if needs_followup else None,
        followup_question=followup_question,
    )


class ScriptedLLM:
    """schema ごとに固定値を返し、Evaluation はスクリプト順に返す偽 LLM。"""

    def __init__(self, evaluations: list[Evaluation]) -> None:
        self._evaluations = evaluations
        self._idx = 0
        self._q = 0

    def generate_structured(
        self, *, system: str, prompt: str, schema: type[BaseModel]
    ) -> BaseModel:
        if schema is Theme:
            return Theme(id="theme", label="実績", aim="再現性を確認する")
        if schema is Question:
            self._q += 1
            return Question(text=f"質問{self._q}です。", evaluation_dimensions=["具体性"])
        if schema is Evaluation:
            ev = self._evaluations[self._idx]
            self._idx += 1
            return ev
        raise AssertionError(f"unexpected schema: {schema}")

    def stream_text(self, *, system: str, prompt: str) -> Iterator[str]:
        yield "## 講評\n"
        yield "思考フレームは良好。\n"
        yield "## 次に意識すべきこと\n結論から話す。"


def _parse_sse(body: str) -> tuple[str, list[dict[str, object]]]:
    """SSE 本文を (連結テキスト, done ペイロード列) にパースする。"""
    text = ""
    done: list[dict[str, object]] = []
    for frame in body.split("\n\n"):
        if not frame.strip():
            continue
        is_done = "event: done" in frame
        for line in frame.splitlines():
            if line.startswith("data: "):
                payload = json.loads(line[len("data: ") :])
                if is_done:
                    done.append(payload)
                else:
                    text += str(payload["text"])
    return text, done


@pytest.fixture
def client(required_env: None, tmp_path: Path) -> Iterator[TestClient]:
    """fake LLM を載せた Orchestrator を依存に差し込んだ TestClient。"""
    from interview_trainer.api.sessions import get_orchestrator
    from interview_trainer.main import app

    evaluations = [
        _eval(needs_followup=True, followup_question="なぜそう判断したのですか？"),  # turn0 主回答
        _eval(needs_followup=False, followup_question=None),  # turn0 深掘り回答
        _eval(needs_followup=False, followup_question=None),  # turn1 主回答
    ]
    orchestrator = Orchestrator(
        llm=ScriptedLLM(evaluations),
        store=SessionStore(str(tmp_path / "loop.db")),
        max_turns=2,
    )
    app.dependency_overrides[get_orchestrator] = lambda: orchestrator
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_text_only_turn_loop(client: TestClient) -> None:
    # 1) セッション開始 → 初回テーマ・質問
    res = client.post(
        "/api/sessions",
        json={"job_category": "エンジニア", "interview_stage": "first"},
    )
    assert res.status_code == 200
    created = res.json()
    sid = created["session_id"]
    assert created["max_turns"] == 2
    assert created["turn"]["turn_idx"] == 0
    assert created["turn"]["question"]["text"]

    # 2) 主回答 → 深掘り質問が返る
    res = client.post(
        f"/api/sessions/{sid}/answer",
        json={"turn_idx": 0, "transcript": "リリースを立て直しました。"},
    )
    assert res.status_code == 200
    ans = res.json()
    assert ans["needs_followup"] is True
    assert ans["next"] == "followup"
    assert ans["followup_question"] == "なぜそう判断したのですか？"

    # 3) 深掘り回答 → フィードバックへ
    res = client.post(
        f"/api/sessions/{sid}/answer",
        json={"turn_idx": 0, "transcript": "再発防止を重視したからです。"},
    )
    assert res.json()["next"] == "feedback"

    # 4) フィードバック（SSE）→ 次ターンへ遷移
    res = client.post(f"/api/sessions/{sid}/feedback", json={"turn_idx": 0})
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/event-stream")
    text, done = _parse_sse(res.text)
    assert "次に意識すべきこと" in text
    assert len(done) == 1
    assert done[0]["has_next"] is True
    assert done[0]["status"] == "in_progress"

    # 5) GET で履歴を確認（turn0 が深掘り1件付きで永続化、pending は turn1）
    res = client.get(f"/api/sessions/{sid}")
    detail = res.json()
    assert len(detail["session"]["turns"]) == 1
    assert len(detail["session"]["turns"][0]["followups"]) == 1
    assert detail["session"]["turns"][0]["feedback"].startswith("## 講評")
    assert detail["pending"]["turn_idx"] == 1

    # 6) turn1 の主回答 → 深掘りなしでフィードバックへ
    res = client.post(
        f"/api/sessions/{sid}/answer",
        json={"turn_idx": 1, "transcript": "コスト削減を達成しました。"},
    )
    assert res.json()["next"] == "feedback"

    # 7) フィードバック → max_turns 到達でセッション完了（サマリ/DONE）
    res = client.post(f"/api/sessions/{sid}/feedback", json={"turn_idx": 1})
    _, done = _parse_sse(res.text)
    assert done[0]["has_next"] is False
    assert done[0]["status"] == "completed"

    # 8) サマリ: 全ターンが永続化され、status は completed
    detail = client.get(f"/api/sessions/{sid}").json()
    assert detail["session"]["status"] == "completed"
    assert len(detail["session"]["turns"]) == 2
    assert detail["pending"] is None

    # 9) 一覧に1件
    listed = client.get("/api/sessions").json()
    assert len(listed) == 1
    assert listed[0]["id"] == sid


def test_max_turns_override_single_question(client: TestClient) -> None:
    """max_turns=1 を指定すると、1ターンで即セッション完了する（短時間練習）。"""
    res = client.post(
        "/api/sessions?max_turns=1",
        json={"job_category": "エンジニア", "interview_stage": "first"},
    )
    assert res.status_code == 200
    sid = res.json()["session_id"]
    assert res.json()["max_turns"] == 1

    # 主回答（このスクリプトの先頭評価は needs_followup=True だが、深掘りして feedback でも可）。
    # ここでは深掘りなしで feedback へ進めるため turn1 用の評価を使い回さず、深掘り1回で確定させる。
    res = client.post(
        f"/api/sessions/{sid}/answer",
        json={"turn_idx": 0, "transcript": "リリースを立て直しました。"},
    )
    if res.json()["next"] == "followup":
        res = client.post(
            f"/api/sessions/{sid}/answer",
            json={"turn_idx": 0, "transcript": "再発防止を重視したからです。"},
        )
    assert res.json()["next"] == "feedback"

    # フィードバック確定で max_turns=1 到達 → 即完了。
    res = client.post(f"/api/sessions/{sid}/feedback", json={"turn_idx": 0})
    _, done = _parse_sse(res.text)
    assert done[0]["has_next"] is False
    assert done[0]["status"] == "completed"

    detail = client.get(f"/api/sessions/{sid}").json()
    assert detail["session"]["status"] == "completed"
    assert len(detail["session"]["turns"]) == 1


def test_max_turns_override_clamped_to_default(client: TestClient) -> None:
    """既定上限（このfixtureでは2）を超える指定は上限にクランプされる。"""
    res = client.post(
        "/api/sessions?max_turns=99",
        json={"job_category": "エンジニア", "interview_stage": "first"},
    )
    assert res.status_code == 200
    assert res.json()["max_turns"] == 2


def test_unknown_session_returns_404(client: TestClient) -> None:
    res = client.post(
        "/api/sessions/nope/answer",
        json={"turn_idx": 0, "transcript": "x"},
    )
    assert res.status_code == 404
