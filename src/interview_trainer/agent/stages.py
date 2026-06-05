"""面接ステージ別の着眼点（設計書 §8）。

各ステージの典型像を**プロンプト注入用の短いテキスト**として持つ。内容は
面接・採用に関する一般的な知識に基づく汎用的な記述で、固定のコーパスや
分類体系は持たない。
"""

from __future__ import annotations

from dataclasses import dataclass

from interview_trainer.schemas import FollowupLayer, InterviewStage


@dataclass(frozen=True)
class StageGuidance:
    """1ステージ分の着眼点テキスト。"""

    persona: str  # 面接官像
    focus: str  # 主眼
    opening: str  # 冒頭の典型
    depth: str  # 深掘りで狙う層（表層→中層→本質層）


# 汎用的なステージ別ガイダンス（設計書 §8 の表に対応）。
STAGE_GUIDANCE: dict[InterviewStage, StageGuidance] = {
    InterviewStage.FIRST: StageGuidance(
        persona="人事または現場担当者",
        focus="経歴・スキルの事実確認と、転職理由の整合性",
        opening="自己紹介や職務要約から入るのが自然",
        depth="表層（事実・経緯）〜中層（理由・背景）を中心に確認する",
    ),
    InterviewStage.SECOND: StageGuidance(
        persona="現場責任者またはマネージャ",
        focus="実績の再現性・具体性と、現場への適合",
        opening="簡潔な経歴確認から実績の深掘りへ進む",
        depth="中層（理由・背景）を中心に、必要に応じて本質層（動機・価値観）へ降りる",
    ),
    InterviewStage.FINAL: StageGuidance(
        persona="役員クラス",
        focus="志望動機・価値観/ビジョン適合・入社意思",
        opening="自己紹介は省略し、動機と意思決定の核心から入る",
        depth="早めに本質層（動機・価値観）へ降りる",
    ),
}


def guidance_for(stage: InterviewStage) -> StageGuidance:
    """ステージに対応する着眼点を返す。"""
    return STAGE_GUIDANCE[stage]


def guidance_text(stage: InterviewStage) -> str:
    """プロンプトに注入するための整形済みテキストを返す。"""
    g = guidance_for(stage)
    return (
        f"面接ステージ: {stage.value}\n"
        f"- 面接官像: {g.persona}\n"
        f"- 主眼: {g.focus}\n"
        f"- 冒頭の典型: {g.opening}\n"
        f"- 深掘りの方針: {g.depth}"
    )


# 深掘りの「起点」層（設計書 §8）。CombinedEvaluator はこの層を基準に一段ずつ
# 深い層へラダリングする（§5）。FINAL は早めに本質層へ降りるため起点を中層に置く。
_ANCHOR_LAYER: dict[InterviewStage, FollowupLayer] = {
    InterviewStage.FIRST: FollowupLayer.SURFACE,
    InterviewStage.SECOND: FollowupLayer.SURFACE,
    InterviewStage.FINAL: FollowupLayer.REASON,
}


def anchor_layer(stage: InterviewStage) -> FollowupLayer:
    """そのステージで主質問の評価に用いる起点層を返す。

    最初の深掘りは「起点層の一段下」を狙う（例: FIRST は起点=表層 → 初回深掘りは中層）。
    """
    return _ANCHOR_LAYER[stage]
