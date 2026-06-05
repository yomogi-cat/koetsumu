"""ThemePlanner / QuestionSelector の入出力契約（Gemini モック、設計書 §14）。"""

from __future__ import annotations

from collections.abc import Iterator

from pydantic import BaseModel

from interview_trainer.agent.layers.question_selector import QuestionSelector
from interview_trainer.agent.layers.theme_planner import ThemePlanner
from interview_trainer.schemas import (
    CandidateProfile,
    InterviewStage,
    Question,
    Theme,
)


class FakeLLM:
    """構造化出力を固定値で返す偽 LLM。呼び出し引数を記録する。"""

    def __init__(self, structured: BaseModel) -> None:
        self._structured = structured
        self.calls: list[tuple[str, str, type[BaseModel]]] = []

    def generate_structured(
        self, *, system: str, prompt: str, schema: type[BaseModel]
    ) -> BaseModel:
        self.calls.append((system, prompt, schema))
        return self._structured

    def stream_text(self, *, system: str, prompt: str) -> Iterator[str]:
        yield ""


def _profile(stage: InterviewStage = InterviewStage.FIRST) -> CandidateProfile:
    return CandidateProfile(
        job_category="エンジニア",
        target_job_category="PM",
        age_range="30代前半",
        interview_stage=stage,
    )


def test_theme_planner_returns_theme() -> None:
    theme = Theme(id="motivation", label="志望動機", aim="動機の核を確認する")
    llm = FakeLLM(theme)
    planner = ThemePlanner(llm)

    result = planner.plan(profile=_profile(), used_themes=["自己紹介"], turn_idx=2)

    assert result is theme
    # スキーマ・プロフィール・既出テーマ・ターンがプロンプトへ渡る。
    system, prompt, schema = llm.calls[0]
    assert schema is Theme
    assert "エンジニア" in prompt
    assert "自己紹介" in prompt
    assert "ターン 2" in prompt


def test_question_selector_returns_question() -> None:
    question = Question(
        text="これまでで最も困難だった経験は？", evaluation_dimensions=["具体性", "再現性"]
    )
    llm = FakeLLM(question)
    selector = QuestionSelector(llm)
    theme = Theme(id="achievement", label="実績", aim="再現性を確認する")

    result = selector.select(
        profile=_profile(), theme=theme, used_questions=["自己紹介をお願いします"]
    )

    assert result is question
    system, prompt, schema = llm.calls[0]
    assert schema is Question
    assert "実績" in prompt  # テーマのラベル
    assert "再現性を確認する" in prompt  # テーマの狙い
    assert "自己紹介をお願いします" in prompt  # 既出質問


def test_stage_guidance_changes_prompt() -> None:
    """ステージが変われば注入される着眼点（プロンプト）が変わる。"""
    theme = Theme(id="x", label="x", aim="x")
    first_llm = FakeLLM(theme)
    final_llm = FakeLLM(theme)

    ThemePlanner(first_llm).plan(profile=_profile(InterviewStage.FIRST), turn_idx=1)
    ThemePlanner(final_llm).plan(profile=_profile(InterviewStage.FINAL), turn_idx=1)

    first_prompt = first_llm.calls[0][1]
    final_prompt = final_llm.calls[0][1]
    assert first_prompt != final_prompt
    assert "first" in first_prompt
    assert "final" in final_prompt
