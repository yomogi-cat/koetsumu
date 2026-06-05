"""Layer 1: ThemePlanner — 次に掘るテーマを1つ生成する（設計書 §5）。"""

from __future__ import annotations

from interview_trainer.agent.prompts import THEME_PLANNER_SYSTEM, theme_planner_prompt
from interview_trainer.llm import LLM
from interview_trainer.schemas import CandidateProfile, Theme


class ThemePlanner:
    """プロフィール＋ステージ＋既出テーマから次のテーマを生成する。"""

    def __init__(self, llm: LLM) -> None:
        self._llm = llm

    def plan(
        self,
        *,
        profile: CandidateProfile,
        used_themes: list[str] | None = None,
        turn_idx: int,
    ) -> Theme:
        """次に掘るテーマを1つ返す。"""
        prompt = theme_planner_prompt(
            profile=profile,
            used_themes=used_themes or [],
            turn_idx=turn_idx,
        )
        return self._llm.generate_structured(
            system=THEME_PLANNER_SYSTEM,
            prompt=prompt,
            schema=Theme,
        )
