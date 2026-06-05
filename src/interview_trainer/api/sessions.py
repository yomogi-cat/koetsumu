"""セッション/ターンの REST + SSE（設計書 §10）。

テキスト入力で「開始 → 質問 → 回答 → 評価 → 深掘り → フィードバック → サマリ」を
一周させる。フィードバックは SSE（text/event-stream）でストリーミングする。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from interview_trainer.agent.orchestrator import (
    AnswerOutcome,
    CreatedSession,
    InvalidTurnState,
    Orchestrator,
    SessionNotFound,
    StartedTurn,
)
from interview_trainer.llm import LLMError
from interview_trainer.schemas import CandidateProfile, Session

router = APIRouter(prefix="/api")

logger = logging.getLogger("interview_trainer.api")

# Gemini 由来の失敗をユーザーに見せる平易なメッセージ（設計書 §13）。
LLM_ERROR_MESSAGE = "AI の応答生成に失敗しました。時間をおいて再度お試しください。"


def get_orchestrator(request: Request) -> Orchestrator:
    """アプリ起動時に組み立てた Orchestrator を返す（テストは override する）。"""
    orchestrator = getattr(request.app.state, "orchestrator", None)
    if not isinstance(orchestrator, Orchestrator):  # pragma: no cover - 実行時の保険
        raise HTTPException(status_code=503, detail="orchestrator is not configured")
    return orchestrator


# FastAPI 依存の型エイリアス（Annotated 形式で B008 を回避）。
OrchestratorDep = Annotated[Orchestrator, Depends(get_orchestrator)]


class AnswerRequest(BaseModel):
    turn_idx: int
    transcript: str


class FeedbackRequest(BaseModel):
    turn_idx: int


class SessionDetail(BaseModel):
    """セッション全体（履歴）＋未回答の主質問（あれば）。"""

    session: Session
    pending: StartedTurn | None  # 未回答の主質問（再起動後・完了後は None）


@router.post("/sessions", response_model=CreatedSession)
def create_session(
    profile: CandidateProfile,
    orchestrator: OrchestratorDep,
    max_turns: int | None = None,
) -> CreatedSession:
    """セッションを作成し、初回テーマ・質問を返す。

    `max_turns`（任意・クエリ）でこのセッションのターン数を指定できる
    （短時間練習など）。範囲外は orchestrator 側で 1〜既定上限にクランプされる。
    """
    try:
        return orchestrator.create_session(profile, max_turns=max_turns)
    except LLMError as exc:
        logger.error("LLM 呼び出し失敗 (create_session): %s", exc)
        raise HTTPException(status_code=502, detail=LLM_ERROR_MESSAGE) from exc


@router.post("/sessions/{session_id}/answer", response_model=AnswerOutcome)
def submit_answer(
    session_id: str,
    body: AnswerRequest,
    orchestrator: OrchestratorDep,
) -> AnswerOutcome:
    """回答を提出し、評価＋（深掘り質問 or フィードバック合図）を返す。"""
    try:
        return orchestrator.submit_answer(
            session_id, turn_idx=body.turn_idx, transcript=body.transcript
        )
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail="session not found") from exc
    except InvalidTurnState as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LLMError as exc:
        logger.error("LLM 呼び出し失敗 (submit_answer): %s", exc)
        raise HTTPException(status_code=502, detail=LLM_ERROR_MESSAGE) from exc


@router.post("/sessions/{session_id}/feedback")
def stream_feedback(
    session_id: str,
    body: FeedbackRequest,
    orchestrator: OrchestratorDep,
) -> StreamingResponse:
    """フィードバックを SSE でストリーミングし、確定後に次ターンへ遷移する。"""
    try:
        chunks = orchestrator.stream_feedback(session_id, turn_idx=body.turn_idx)
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail="session not found") from exc
    except InvalidTurnState as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    def event_stream() -> Iterator[str]:
        collected: list[str] = []
        try:
            for token in chunks:
                collected.append(token)
                yield f"data: {json.dumps({'text': token}, ensure_ascii=False)}\n\n"
            result = orchestrator.finalize_turn(
                session_id, turn_idx=body.turn_idx, feedback="".join(collected)
            )
        except LLMError as exc:
            logger.error("LLM 呼び出し失敗 (stream_feedback): %s", exc)
            payload = json.dumps({"message": LLM_ERROR_MESSAGE}, ensure_ascii=False)
            yield f"event: error\ndata: {payload}\n\n"
            return
        payload = json.dumps(result.model_dump(), ensure_ascii=False)
        yield f"event: done\ndata: {payload}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/sessions/{session_id}", response_model=SessionDetail)
def get_session(
    session_id: str,
    orchestrator: OrchestratorDep,
) -> SessionDetail:
    """セッション全体（履歴・サマリ）と未回答の主質問を返す。"""
    try:
        session = orchestrator.get_session(session_id)
    except SessionNotFound as exc:
        raise HTTPException(status_code=404, detail="session not found") from exc
    pending = orchestrator.pending_turn(session_id)
    return SessionDetail(session=session, pending=pending)


@router.get("/sessions", response_model=list[Session])
def list_sessions(
    orchestrator: OrchestratorDep,
) -> list[Session]:
    """セッション一覧（履歴閲覧）。"""
    return orchestrator.list_sessions()
