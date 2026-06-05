"""Layer 3+4: CombinedEvaluator（評価＋深掘り判定を1コール、設計書 §5）。

二層ルーブリック（思考／表現フレーム）で評価し、深掘りの要否・狙う層・深掘り質問を
1 LLM コールで得る。LLM の出力は Python 側でも軽く検証し、深掘りラダリング
（表層→中層→本質層）と最大深さを決定的に担保する。
"""

from __future__ import annotations

from interview_trainer.agent.prompts import (
    COMBINED_EVALUATOR_SYSTEM,
    combined_evaluator_prompt,
)
from interview_trainer.llm import LLM
from interview_trainer.schemas import CandidateProfile, Evaluation, FollowupLayer

# 1ターンあたりの最大深掘り回数（設計書 §5）。
MAX_FOLLOWUP_DEPTH = 2

# 深掘りで一段深い層へ降りる対応（本質層の先は無い）。
_DEEPER_LAYER: dict[FollowupLayer, FollowupLayer | None] = {
    FollowupLayer.SURFACE: FollowupLayer.REASON,
    FollowupLayer.REASON: FollowupLayer.CORE,
    FollowupLayer.CORE: None,
}


def _gap_count(evaluation: Evaluation) -> int:
    """不足（achieved=False）の評価軸数を数える。"""
    return sum(1 for axis in evaluation.axes if not axis.achieved)


def apply_followup_policy(
    evaluation: Evaluation,
    *,
    current_depth: int,
    current_layer: FollowupLayer,
) -> Evaluation:
    """LLM の深掘り判断を Python 側で軽く検証・補正する（設計書 §5）。

    - 最大深さ（MAX_FOLLOWUP_DEPTH）に達していたら深掘りを打ち切る。
    - 既に本質層なら、これ以上降りられないので打ち切る。
    - 不足軸が2つ以上なら、LLM が不要と言っても深掘りを継続する。
    - 継続する場合、次に狙う層は現在の層の一段下に決定的に設定する。
    """
    result = evaluation.model_copy(deep=True)

    def _stop() -> Evaluation:
        result.needs_followup = False
        result.next_layer = None
        result.followup_question = None
        return result

    if current_depth >= MAX_FOLLOWUP_DEPTH:
        return _stop()

    deeper = _DEEPER_LAYER[current_layer]
    if deeper is None:
        return _stop()

    continue_followup = result.needs_followup or _gap_count(result) >= 2
    if not continue_followup:
        return _stop()

    result.needs_followup = True
    result.next_layer = deeper
    return result


class CombinedEvaluator:
    """二層ルーブリック評価＋深掘り判定を1コールで行う（Layer 3+4）。"""

    def __init__(self, llm: LLM) -> None:
        self._llm = llm

    def evaluate(
        self,
        *,
        profile: CandidateProfile,
        question: str,
        transcript: str,
        current_depth: int = 0,
        current_layer: FollowupLayer = FollowupLayer.SURFACE,
    ) -> Evaluation:
        """回答を評価し、深掘り方針を反映した Evaluation を返す。"""
        prompt = combined_evaluator_prompt(
            profile=profile,
            question=question,
            transcript=transcript,
            current_depth=current_depth,
            current_layer=current_layer,
            max_followup_depth=MAX_FOLLOWUP_DEPTH,
        )
        raw = self._llm.generate_structured(
            system=COMBINED_EVALUATOR_SYSTEM,
            prompt=prompt,
            schema=Evaluation,
        )
        return apply_followup_policy(
            raw,
            current_depth=current_depth,
            current_layer=current_layer,
        )
