"""CombinedEvaluator / FeedbackGenerator の検証（Gemini モック、設計書 §14）。"""

from __future__ import annotations

from collections.abc import Iterator

from pydantic import BaseModel

from interview_trainer.agent.layers.combined_evaluator import (
    MAX_FOLLOWUP_DEPTH,
    CombinedEvaluator,
    apply_followup_policy,
)
from interview_trainer.agent.layers.feedback_generator import FeedbackGenerator
from interview_trainer.schemas import (
    CandidateProfile,
    Evaluation,
    EvaluationAxis,
    FollowupLayer,
    FrameKind,
    InterviewStage,
)


def _profile(stage: InterviewStage = InterviewStage.FIRST) -> CandidateProfile:
    return CandidateProfile(job_category="エンジニア", interview_stage=stage)


def _axes(*achieved: bool) -> list[EvaluationAxis]:
    return [
        EvaluationAxis(
            name=f"軸{i}",
            frame=FrameKind.THINKING if i % 2 == 0 else FrameKind.EXPRESSION,
            achieved=a,
            comment="c",
        )
        for i, a in enumerate(achieved)
    ]


def _evaluation(
    *,
    achieved: tuple[bool, ...],
    needs_followup: bool,
    next_layer: FollowupLayer | None = FollowupLayer.CORE,
    followup_question: str | None = "なぜそう判断したのですか？",
) -> Evaluation:
    return Evaluation(
        axes=_axes(*achieved),
        weak_pattern_labels=["結論が後回し"],
        needs_followup=needs_followup,
        next_layer=next_layer,
        followup_question=followup_question,
    )


# --- apply_followup_policy（決定的なラダリング／上限制御） ---


def test_policy_caps_at_max_depth() -> None:
    ev = _evaluation(achieved=(False, False), needs_followup=True)
    out = apply_followup_policy(
        ev, current_depth=MAX_FOLLOWUP_DEPTH, current_layer=FollowupLayer.REASON
    )
    assert out.needs_followup is False
    assert out.next_layer is None
    assert out.followup_question is None


def test_policy_stops_at_core_layer() -> None:
    """既に本質層なら、これ以上深掘りしない。"""
    ev = _evaluation(achieved=(False, False), needs_followup=True)
    out = apply_followup_policy(ev, current_depth=0, current_layer=FollowupLayer.CORE)
    assert out.needs_followup is False
    assert out.next_layer is None


def test_policy_ladders_one_layer_deeper() -> None:
    ev = _evaluation(achieved=(True, True), needs_followup=True)
    out = apply_followup_policy(ev, current_depth=0, current_layer=FollowupLayer.SURFACE)
    assert out.needs_followup is True
    assert out.next_layer is FollowupLayer.REASON  # 表層→中層
    assert out.followup_question == "なぜそう判断したのですか？"


def test_policy_gap_override_forces_followup() -> None:
    """不足軸が2つ以上なら、LLM が不要と言っても継続する。"""
    ev = _evaluation(achieved=(False, False, True), needs_followup=False)
    out = apply_followup_policy(ev, current_depth=0, current_layer=FollowupLayer.REASON)
    assert out.needs_followup is True
    assert out.next_layer is FollowupLayer.CORE  # 中層→本質層


def test_policy_no_followup_when_solid() -> None:
    ev = _evaluation(achieved=(True, True), needs_followup=False)
    out = apply_followup_policy(ev, current_depth=0, current_layer=FollowupLayer.SURFACE)
    assert out.needs_followup is False
    assert out.next_layer is None
    assert out.followup_question is None


# --- CombinedEvaluator（LLM 配線＋ポリシー適用） ---


class _FakeStructLLM:
    def __init__(self, evaluation: Evaluation) -> None:
        self._evaluation = evaluation
        self.calls: list[tuple[str, str, type[BaseModel]]] = []

    def generate_structured(
        self, *, system: str, prompt: str, schema: type[BaseModel]
    ) -> BaseModel:
        self.calls.append((system, prompt, schema))
        return self._evaluation

    def stream_text(self, *, system: str, prompt: str) -> Iterator[str]:
        yield ""


def test_evaluator_returns_structured_evaluation() -> None:
    llm = _FakeStructLLM(_evaluation(achieved=(True, False), needs_followup=True))
    evaluator = CombinedEvaluator(llm)

    out = evaluator.evaluate(
        profile=_profile(),
        question="最も困難だった経験は？",
        transcript="チームのリリースを立て直しました。",
        current_depth=0,
        current_layer=FollowupLayer.SURFACE,
    )

    assert isinstance(out, Evaluation)
    _, prompt, schema = llm.calls[0]
    assert schema is Evaluation
    assert "最も困難だった経験は？" in prompt
    assert "チームのリリースを立て直しました。" in prompt
    # ラダリングが適用される（SURFACE → REASON）。
    assert out.next_layer is FollowupLayer.REASON


def test_evaluator_applies_depth_cap_even_if_llm_wants_followup() -> None:
    llm = _FakeStructLLM(_evaluation(achieved=(False, False), needs_followup=True))
    evaluator = CombinedEvaluator(llm)

    out = evaluator.evaluate(
        profile=_profile(),
        question="q",
        transcript="t",
        current_depth=MAX_FOLLOWUP_DEPTH,
        current_layer=FollowupLayer.CORE,
    )

    assert out.needs_followup is False
    assert out.followup_question is None


# --- FeedbackGenerator（ストリーミング） ---


class _FakeStreamLLM:
    def __init__(self, chunks: list[str]) -> None:
        self._chunks = chunks
        self.calls: list[tuple[str, str]] = []

    def generate_structured(
        self, *, system: str, prompt: str, schema: type[BaseModel]
    ) -> BaseModel:
        raise AssertionError("FeedbackGenerator は構造化出力を使わない")

    def stream_text(self, *, system: str, prompt: str) -> Iterator[str]:
        self.calls.append((system, prompt))
        yield from self._chunks


def test_feedback_generator_streams_markdown() -> None:
    llm = _FakeStreamLLM(
        ["## 講評\n", "思考フレーム: 良好。\n", "## 次に意識すべきこと\n結論を先に。"]
    )
    generator = FeedbackGenerator(llm)
    ev = _evaluation(achieved=(True, False), needs_followup=False)

    chunks = list(
        generator.stream(
            profile=_profile(),
            question="q",
            transcript="現場の数字を3点で説明しました。",
            evaluation=ev,
        )
    )

    assert "".join(chunks).count("次に意識すべきこと") == 1
    _, prompt = llm.calls[0]
    assert "現場の数字を3点で説明しました。" in prompt
