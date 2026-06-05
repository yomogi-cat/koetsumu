"""Layer 5: FeedbackGenerator — フィードバックをストリーミング生成（設計書 §5）。"""

from __future__ import annotations

from collections.abc import Iterator

from interview_trainer.agent.prompts import (
    FEEDBACK_GENERATOR_SYSTEM,
    feedback_generator_prompt,
)
from interview_trainer.llm import LLM
from interview_trainer.schemas import CandidateProfile, Evaluation, Followup


class FeedbackGenerator:
    """思考／表現フレームを切り分けた講評を Markdown でストリーム生成する。"""

    def __init__(self, llm: LLM) -> None:
        self._llm = llm

    def stream(
        self,
        *,
        profile: CandidateProfile,
        question: str,
        transcript: str,
        evaluation: Evaluation,
        followups: list[Followup] | None = None,
    ) -> Iterator[str]:
        """フィードバック Markdown を逐次 yield する。"""
        prompt = feedback_generator_prompt(
            profile=profile,
            question=question,
            transcript=transcript,
            evaluation=evaluation,
            followups=followups or [],
        )
        yield from self._llm.stream_text(
            system=FEEDBACK_GENERATOR_SYSTEM,
            prompt=prompt,
        )
