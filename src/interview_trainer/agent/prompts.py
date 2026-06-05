"""各レイヤーのプロンプト。

ここに置くのは PREP / STAR など一般的な面接フレームワークと、汎用的な指示文だけ。
固定の分類体系やコーパスは持たず、各レイヤーの出力はプロフィール・ステージ・
フレームワークから都度生成する（設計書 §5）。
"""

from __future__ import annotations

from interview_trainer.agent.stages import guidance_text
from interview_trainer.schemas import (
    CandidateProfile,
    Evaluation,
    Followup,
    FollowupLayer,
    Theme,
)


def _profile_block(profile: CandidateProfile) -> str:
    """プロフィールをプロンプト用の箇条書きに整形する。"""
    lines = [
        f"- 現職: {profile.job_category}",
        f"- 希望職種: {profile.target_job_category or '（指定なし）'}",
        f"- 年代: {profile.age_range or '（指定なし）'}",
    ]
    # 志望企業は任意。指定がある場合のみプロンプトに含める（無指定で行を増やさない）。
    if profile.target_company:
        lines.append(f"- 志望企業: {profile.target_company}")
    return "\n".join(lines)


THEME_PLANNER_SYSTEM = (
    "あなたは経験豊富な採用面接官です。求職者のプロフィールと面接ステージに応じて、"
    "次に掘り下げるべき面接テーマを1つだけ選びます。"
    "テーマは一般的な面接知識に基づき、ステージの主眼に沿って選んでください。"
    "既出のテーマとは重複させないこと。"
    "出力は指定スキーマに厳密に従い、id は英小文字スネークケースの短い識別子にしてください。"
)


def theme_planner_prompt(
    *,
    profile: CandidateProfile,
    used_themes: list[str],
    turn_idx: int,
) -> str:
    """ThemePlanner（Layer 1）のユーザープロンプトを組み立てる。"""
    used = "、".join(used_themes) if used_themes else "（まだ無し）"
    return (
        f"{guidance_text(profile.interview_stage)}\n\n"
        f"求職者プロフィール:\n{_profile_block(profile)}\n\n"
        f"これはターン {turn_idx} です。\n"
        f"既出のテーマ: {used}\n\n"
        "上記を踏まえ、このターンで掘り下げる面接テーマを1つ生成してください。"
    )


QUESTION_SELECTOR_SYSTEM = (
    "あなたは経験豊富な採用面接官です。与えられたテーマに沿って、求職者に投げかける"
    "質問文を1つだけ作成します。質問は具体的で、ステージの主眼に合致し、"
    "PREP（結論→理由→具体例→結論）や STAR（状況→課題→行動→結果）といった一般的な"
    "回答フレームで答えやすい問いにしてください。\n"
    "【重要・1問1論点】質問は論点を1つに絞ること。"
    "「課題」「改善の働きかけ」「転職理由」「入社後にやりたいこと」のような複数の問いを"
    "『また』『あわせて』『〜と、その上で』などの接続詞で1文に連結しないこと。"
    "複数を聞きたくなっても、まず最も中心的な1点だけを問い、残りは後続の深掘りに委ねる"
    "（深掘りは別レイヤーが担当する）。回答者が『何から答えればよいか』迷わない、"
    "単一の焦点を持つ簡潔な質問にすること。\n"
    "あわせて、この質問で評価したい観点（evaluation_dimensions）を汎用的な言葉で2〜4個挙げてください。"
    "既出の質問とは重複させないこと。出力は指定スキーマに厳密に従ってください。"
)


def question_selector_prompt(
    *,
    profile: CandidateProfile,
    theme: Theme,
    used_questions: list[str],
) -> str:
    """QuestionSelector（Layer 2）のユーザープロンプトを組み立てる。"""
    used = "\n".join(f"- {q}" for q in used_questions) if used_questions else "（まだ無し）"
    return (
        f"{guidance_text(profile.interview_stage)}\n\n"
        f"求職者プロフィール:\n{_profile_block(profile)}\n\n"
        f"今回のテーマ:\n- ラベル: {theme.label}\n- 狙い: {theme.aim}\n\n"
        f"既出の質問:\n{used}\n\n"
        "このテーマに沿った面接質問を1つ生成してください。"
    )


# 深掘りラダリングの層を、プロンプトに書く日本語ラベルへ対応づける。
_LAYER_LABEL: dict[FollowupLayer, str] = {
    FollowupLayer.SURFACE: "表層（事実・経緯）",
    FollowupLayer.REASON: "中層（理由・背景）",
    FollowupLayer.CORE: "本質層（動機・価値観）",
}


COMBINED_EVALUATOR_SYSTEM = (
    "あなたは経験豊富な採用面接官です。求職者の回答を、二層のルーブリックで評価します。\n"
    "- 思考フレーム（thinking, 中身の捉え方): "
    "質問意図の理解／経験の意味づけ・解像度／論点の一貫性\n"
    "- 表現フレーム（expression, 伝え方): 結論先出し（PREP/STAR の型）／定量根拠／簡潔さ\n"
    "各評価軸について、所属フレーム（thinking / expression）と "
    "achieved（満たした=true / 不足=false）と"
    "簡潔なコメントを返してください。弱点ラベル（weak_pattern_labels）は、"
    "一般的な面接知識の範囲で、汎用的な言葉で生成すること。\n"
    "さらに、深掘りが必要か（needs_followup）と、必要なら次に狙う深掘り層（next_layer）および"
    "その層に向けた深掘り質問（followup_question）を返してください。"
    "深掘りは表層→中層→本質層の順に一段ずつ降ろし、深掘り質問は求職者の実際の回答テキストに密着させ、"
    "汎用テンプレ語彙の流用を避けてください。出力は指定スキーマに厳密に従ってください。"
)


def combined_evaluator_prompt(
    *,
    profile: CandidateProfile,
    question: str,
    transcript: str,
    current_depth: int,
    current_layer: FollowupLayer,
    max_followup_depth: int,
) -> str:
    """CombinedEvaluator（Layer 3+4）のユーザープロンプトを組み立てる。"""
    remaining = max(0, max_followup_depth - current_depth)
    return (
        f"{guidance_text(profile.interview_stage)}\n\n"
        f"求職者プロフィール:\n{_profile_block(profile)}\n\n"
        f"質問:\n{question}\n\n"
        f"求職者の回答（文字起こし）:\n{transcript}\n\n"
        f"現在の深掘り状況: 深さ {current_depth} / 直近の層 {_LAYER_LABEL[current_layer]}、"
        f"残り深掘り可能回数 {remaining}。\n\n"
        "この回答を二層ルーブリックで評価し、深掘りの要否と次に狙う層・深掘り質問を判断してください。"
    )


def _evaluation_summary(evaluation: Evaluation) -> str:
    """評価を講評プロンプト用に箇条書きへ整形する。"""
    lines = []
    for axis in evaluation.axes:
        mark = "達成" if axis.achieved else "不足"
        lines.append(f"- [{axis.frame.value}] {axis.name}: {mark} — {axis.comment}")
    if evaluation.weak_pattern_labels:
        lines.append(f"- 弱点ラベル: {'、'.join(evaluation.weak_pattern_labels)}")
    return "\n".join(lines)


FEEDBACK_GENERATOR_SYSTEM = (
    "あなたは面接コーチです。求職者の回答に対し、思考フレーム（中身の捉え方）と"
    "表現フレーム（伝え方）を切り分けて講評するフィードバックを Markdown で書きます。\n"
    "「考え方の問題なのか／伝え方の問題なのか」が読み手に伝わるように整理し、"
    "良かった点と改善点を具体的に示してください。"
    "最後に必ず『次に意識すべきこと』という見出しで、次回に向けた要点を簡潔にまとめてください。"
    "一般的な面接知識の範囲で書くこと。"
)


def feedback_generator_prompt(
    *,
    profile: CandidateProfile,
    question: str,
    transcript: str,
    evaluation: Evaluation,
    followups: list[Followup],
) -> str:
    """FeedbackGenerator（Layer 5）のユーザープロンプトを組み立てる。"""
    if followups:
        fu_lines = []
        for fu in followups:
            fu_lines.append(
                f"- [{_LAYER_LABEL[fu.layer]}] 質問: {fu.question}\n  回答: {fu.transcript}"
            )
        followup_block = "\n".join(fu_lines)
    else:
        followup_block = "（深掘りなし）"
    return (
        f"{guidance_text(profile.interview_stage)}\n\n"
        f"質問:\n{question}\n\n"
        f"求職者の回答（文字起こし）:\n{transcript}\n\n"
        f"評価:\n{_evaluation_summary(evaluation)}\n\n"
        f"深掘りのやり取り:\n{followup_block}\n\n"
        "上記を踏まえ、思考フレームと表現フレームを切り分けたフィードバックを "
        "Markdown で書いてください。"
    )
