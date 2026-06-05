"""ターン状態機械・レイヤー協調（設計書 §6）。

テキスト入力で「開始 → 質問 → 回答 → 評価 → 深掘り → フィードバック → サマリ」を
一周させる。完了したターンは SQLite に永続化する。進行中ターンの一時状態はメモリに持つ
（フェーズ4はテキストで一周することがゴール。音声・再開耐性はフェーズ5以降）。
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel

from interview_trainer.agent.layers.combined_evaluator import CombinedEvaluator
from interview_trainer.agent.layers.feedback_generator import FeedbackGenerator
from interview_trainer.agent.layers.question_selector import QuestionSelector
from interview_trainer.agent.layers.theme_planner import ThemePlanner
from interview_trainer.agent.stages import anchor_layer
from interview_trainer.llm import LLM
from interview_trainer.schemas import (
    CandidateProfile,
    Evaluation,
    Followup,
    FollowupLayer,
    Question,
    Session,
    Theme,
    Turn,
)


class SessionStoreProtocol(Protocol):
    """`store.SessionStore` が満たすべき最小インターフェース（構造的型付け）。"""

    def save(self, session: Session) -> None: ...

    def get(self, session_id: str) -> Session | None: ...

    def list(self) -> list[Session]: ...


class TurnPhase(StrEnum):
    """ターンの状態（設計書 §6）。"""

    SESSION_START = "session_start"
    SHOW_QUESTION = "show_question"
    EVALUATING = "evaluating"
    SHOW_FOLLOWUP = "show_followup"
    GENERATING_FEEDBACK = "generating_feedback"
    SHOW_FEEDBACK = "show_feedback"
    SESSION_SUMMARY = "session_summary"
    DONE = "done"


class StartedTurn(BaseModel):
    """新しいターンで提示する質問。"""

    turn_idx: int
    theme: Theme
    question: Question


class CreatedSession(BaseModel):
    """セッション作成の返り。"""

    session_id: str
    max_turns: int
    turn: StartedTurn


class AnswerOutcome(BaseModel):
    """回答提出の返り（深掘り質問 or フィードバックへの合図）。"""

    needs_followup: bool
    evaluation: Evaluation
    followup_question: str | None
    next: str  # "followup" | "feedback"


class FinalizeResult(BaseModel):
    """フィードバック確定後のターン遷移結果。"""

    status: str  # in_progress | completed
    has_next: bool
    next_turn: StartedTurn | None


@dataclass
class _SessionState:
    """進行中セッションのメモリ状態。"""

    session: Session
    phase: TurnPhase
    # 現ターンの主質問
    turn_idx: int
    theme: Theme
    question: Question
    # 未回答の問い（主質問 or 深掘り質問）
    outstanding_text: str
    outstanding_layer: FollowupLayer
    outstanding_depth: int
    is_main_outstanding: bool = True
    # 蓄積
    main_transcript: str | None = None
    main_evaluation: Evaluation | None = None
    followups: list[Followup] = field(default_factory=list)
    ready_for_feedback: bool = False


class SessionNotFound(KeyError):
    """未知のセッション ID。"""


class InvalidTurnState(ValueError):
    """状態遷移上ありえない操作。"""


class Orchestrator:
    """セッション進行を管理する状態機械。"""

    def __init__(self, *, llm: LLM, store: SessionStoreProtocol, max_turns: int = 5) -> None:
        self._theme_planner = ThemePlanner(llm)
        self._question_selector = QuestionSelector(llm)
        self._evaluator = CombinedEvaluator(llm)
        self._feedback = FeedbackGenerator(llm)
        self._store = store
        self._max_turns = max_turns
        self._states: dict[str, _SessionState] = {}

    # --- セッション作成 / 取得 ---

    def create_session(
        self, profile: CandidateProfile, *, max_turns: int | None = None
    ) -> CreatedSession:
        """セッションを作り、最初のテーマ・質問を生成して返す。

        `max_turns` を渡すとそのセッションのターン数を上書きする（短時間練習など）。
        未指定なら起動時の既定値を使う。1〜既定上限の範囲にクランプする。
        """
        effective_max = self._max_turns if max_turns is None else max_turns
        effective_max = max(1, min(effective_max, self._max_turns))
        session = Session(
            id=uuid.uuid4().hex,
            profile=profile,
            max_turns=effective_max,
            turns=[],
            status="in_progress",
            created_at=datetime.now(UTC).isoformat(),
        )
        state = _SessionState(
            session=session,
            phase=TurnPhase.SESSION_START,
            turn_idx=0,
            theme=Theme(id="", label="", aim=""),
            question=Question(text="", evaluation_dimensions=[]),
            outstanding_text="",
            outstanding_layer=anchor_layer(profile.interview_stage),
            outstanding_depth=0,
        )
        self._states[session.id] = state
        started = self._start_turn(state, turn_idx=0)
        self._store.save(session)
        return CreatedSession(session_id=session.id, max_turns=effective_max, turn=started)

    def get_session(self, session_id: str) -> Session:
        """永続化済みセッション（履歴）を返す。"""
        session = self._store.get(session_id)
        if session is None:
            raise SessionNotFound(session_id)
        return session

    def list_sessions(self) -> list[Session]:
        """全セッションを返す。"""
        return self._store.list()

    def pending_turn(self, session_id: str) -> StartedTurn | None:
        """未回答の主質問があれば返す（再起動後は None）。"""
        state = self._states.get(session_id)
        if state is None or state.phase != TurnPhase.SHOW_QUESTION:
            return None
        return StartedTurn(turn_idx=state.turn_idx, theme=state.theme, question=state.question)

    # --- 回答 → 評価 → 深掘り ---

    def submit_answer(self, session_id: str, *, turn_idx: int, transcript: str) -> AnswerOutcome:
        """回答を評価し、深掘り質問 or フィードバックへの合図を返す。"""
        state = self._require_state(session_id)
        if state.turn_idx != turn_idx:
            raise InvalidTurnState(f"turn_idx mismatch: {turn_idx} != {state.turn_idx}")
        if state.phase not in (TurnPhase.SHOW_QUESTION, TurnPhase.SHOW_FOLLOWUP):
            raise InvalidTurnState(f"cannot answer in phase {state.phase}")

        state.phase = TurnPhase.EVALUATING
        evaluation = self._evaluator.evaluate(
            profile=state.session.profile,
            question=state.outstanding_text,
            transcript=transcript,
            current_depth=state.outstanding_depth,
            current_layer=state.outstanding_layer,
        )

        if state.is_main_outstanding:
            state.main_transcript = transcript
            state.main_evaluation = evaluation
            state.is_main_outstanding = False
        else:
            state.followups.append(
                Followup(
                    layer=state.outstanding_layer,
                    question=state.outstanding_text,
                    transcript=transcript,
                    evaluation=evaluation,
                )
            )

        can_followup = (
            evaluation.needs_followup
            and evaluation.followup_question is not None
            and evaluation.next_layer is not None
        )
        if can_followup:
            assert evaluation.followup_question is not None
            assert evaluation.next_layer is not None
            state.outstanding_text = evaluation.followup_question
            state.outstanding_layer = evaluation.next_layer
            state.outstanding_depth += 1
            state.phase = TurnPhase.SHOW_FOLLOWUP
            return AnswerOutcome(
                needs_followup=True,
                evaluation=evaluation,
                followup_question=evaluation.followup_question,
                next="followup",
            )

        state.ready_for_feedback = True
        state.phase = TurnPhase.GENERATING_FEEDBACK
        return AnswerOutcome(
            needs_followup=False,
            evaluation=evaluation,
            followup_question=None,
            next="feedback",
        )

    # --- フィードバック（ストリーミング）→ 確定・遷移 ---

    def stream_feedback(self, session_id: str, *, turn_idx: int) -> Iterator[str]:
        """フィードバック Markdown を逐次 yield する（確定は finalize_turn）。"""
        state = self._require_state(session_id)
        if state.turn_idx != turn_idx:
            raise InvalidTurnState(f"turn_idx mismatch: {turn_idx} != {state.turn_idx}")
        if not state.ready_for_feedback or state.main_evaluation is None:
            raise InvalidTurnState("turn is not ready for feedback")
        assert state.main_transcript is not None
        yield from self._feedback.stream(
            profile=state.session.profile,
            question=state.question.text,
            transcript=state.main_transcript,
            evaluation=state.main_evaluation,
            followups=state.followups,
        )

    def finalize_turn(self, session_id: str, *, turn_idx: int, feedback: str) -> FinalizeResult:
        """ターンを確定して永続化し、次ターン or 完了へ遷移する。"""
        state = self._require_state(session_id)
        if state.turn_idx != turn_idx:
            raise InvalidTurnState(f"turn_idx mismatch: {turn_idx} != {state.turn_idx}")
        if not state.ready_for_feedback or state.main_evaluation is None:
            raise InvalidTurnState("turn is not ready to finalize")
        assert state.main_transcript is not None

        turn = Turn(
            idx=turn_idx,
            theme=state.theme.label,
            question=state.question.text,
            transcript=state.main_transcript,
            evaluation=state.main_evaluation,
            followups=state.followups,
            feedback=feedback,
        )
        state.session.turns.append(turn)
        state.phase = TurnPhase.SHOW_FEEDBACK

        if len(state.session.turns) >= state.session.max_turns:
            state.session.status = "completed"
            state.phase = TurnPhase.DONE
            self._store.save(state.session)
            return FinalizeResult(status="completed", has_next=False, next_turn=None)

        started = self._start_turn(state, turn_idx=turn_idx + 1)
        self._store.save(state.session)
        return FinalizeResult(status="in_progress", has_next=True, next_turn=started)

    # --- 内部 ---

    def _start_turn(self, state: _SessionState, *, turn_idx: int) -> StartedTurn:
        """新ターンのテーマ・質問を生成し、状態を SHOW_QUESTION にする。"""
        profile = state.session.profile
        used_themes = [t.theme for t in state.session.turns]
        used_questions = [t.question for t in state.session.turns]
        theme = self._theme_planner.plan(
            profile=profile, used_themes=used_themes, turn_idx=turn_idx
        )
        question = self._question_selector.select(
            profile=profile, theme=theme, used_questions=used_questions
        )
        state.turn_idx = turn_idx
        state.theme = theme
        state.question = question
        state.outstanding_text = question.text
        state.outstanding_layer = anchor_layer(profile.interview_stage)
        state.outstanding_depth = 0
        state.is_main_outstanding = True
        state.main_transcript = None
        state.main_evaluation = None
        state.followups = []
        state.ready_for_feedback = False
        state.phase = TurnPhase.SHOW_QUESTION
        return StartedTurn(turn_idx=turn_idx, theme=theme, question=question)

    def _require_state(self, session_id: str) -> _SessionState:
        state = self._states.get(session_id)
        if state is None:
            raise SessionNotFound(session_id)
        return state
