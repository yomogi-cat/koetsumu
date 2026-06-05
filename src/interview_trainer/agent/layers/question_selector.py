"""Layer 2: QuestionSelector — テーマ内の質問文を生成する（設計書 §5）。"""

from __future__ import annotations

from interview_trainer.agent.prompts import (
    QUESTION_SELECTOR_SYSTEM,
    question_selector_prompt,
)
from interview_trainer.llm import LLM
from interview_trainer.schemas import CandidateProfile, Question, Theme


class QuestionSelector:
    """テーマ＋プロフィール＋既出質問から質問文を生成する。"""

    def __init__(self, llm: LLM) -> None:
        self._llm = llm

    def select(
        self,
        *,
        profile: CandidateProfile,
        theme: Theme,
        used_questions: list[str] | None = None,
    ) -> Question:
        """テーマに沿った質問を1つ返す。"""
        prompt = question_selector_prompt(
            profile=profile,
            theme=theme,
            used_questions=used_questions or [],
        )
        return self._llm.generate_structured(
            system=QUESTION_SELECTOR_SYSTEM,
            prompt=prompt,
            schema=Question,
        )
