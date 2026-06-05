"""Pydantic データモデル（設計書 §7）。

レイヤーAI・オーケストレーション・永続化で共有するドメイン型。
評価ラベルは固定の分類体系を持たず、汎用ラベルを生成して扱う。
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class InterviewStage(StrEnum):
    """面接ステージ（設計書 §8）。"""

    FIRST = "first"  # 一次面接
    SECOND = "second"  # 二次面接
    FINAL = "final"  # 最終面接


class CandidateProfile(BaseModel):
    """セッション開始フォームの入力。"""

    job_category: str  # 現職（例: エンジニア）
    target_job_category: str | None = None  # 希望職種（例: PM）
    age_range: str | None = None  # 例: 30代前半
    target_company: str | None = None  # 任意
    interview_stage: InterviewStage  # 必須


class Theme(BaseModel):
    """ThemePlanner（Layer 1）の出力（設計書 §5）。"""

    id: str  # 短い識別子（例: motivation, achievement）
    label: str  # 人間可読のテーマ名
    aim: str  # このテーマで何を掘るか（狙い）


class Question(BaseModel):
    """QuestionSelector（Layer 2）の出力（設計書 §5）。"""

    text: str  # 面接官が発する質問文
    evaluation_dimensions: list[str]  # この質問で見る評価観点（汎用・生成）


class FrameKind(StrEnum):
    """評価ルーブリックの二層フレーム（設計書 §5）。"""

    THINKING = "thinking"  # 思考フレーム（中身の捉え方）
    EXPRESSION = "expression"  # 表現フレーム（伝え方）


class FollowupLayer(StrEnum):
    """深掘りラダリングの狙う層（設計書 §5）。"""

    SURFACE = "surface"  # 表層: 事実・経緯
    REASON = "reason"  # 中層: 理由・背景
    CORE = "core"  # 本質層: 動機・価値観


class EvaluationAxis(BaseModel):
    """評価軸ひとつ（所属フレームと達成可否）。"""

    name: str
    frame: FrameKind  # thinking / expression のどちらに属するか
    achieved: bool
    comment: str


class Evaluation(BaseModel):
    """CombinedEvaluator の構造化出力（設計書 §5）。"""

    axes: list[EvaluationAxis]
    weak_pattern_labels: list[str]  # 汎用的な言葉で都度生成する
    needs_followup: bool
    next_layer: FollowupLayer | None = None  # 次に狙う深掘り層
    followup_question: str | None = None


class Followup(BaseModel):
    """1回の深掘りとその回答・評価。"""

    layer: FollowupLayer  # この深掘りが狙った層
    question: str
    transcript: str
    evaluation: Evaluation | None = None


class Turn(BaseModel):
    """1ターン（質問→回答→評価→深掘り→FB）。"""

    idx: int
    theme: str
    question: str
    transcript: str
    evaluation: Evaluation
    followups: list[Followup] = Field(default_factory=list)
    feedback: str


class Session(BaseModel):
    """セッション全体。"""

    id: str
    profile: CandidateProfile
    max_turns: int = 5
    turns: list[Turn] = Field(default_factory=list)
    status: str  # in_progress / completed
    created_at: str  # ISO8601（呼び出し側で付与）
