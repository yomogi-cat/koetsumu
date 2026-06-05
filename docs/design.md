# 面接練習AI ローカル版（AmiVoice × レイヤーLLM）設計書

> **この文書の位置づけ**: 新規リポジトリ（個人開発・OSS 想定）で Claude Code に読ませて開発を始めるための自己完結設計書。「レイヤーAI構成（多段 LLM で段階的に面接を進める）」という**アーキテクチャの考え方**を軸にゼロから設計する。最終目標は完成アプリの記事を Zenn AmiVoice 春のコンテスト（<https://zenn.dev/contests/zennfes-spring-2026-amivoice>）に投稿すること。

---

## 1. コンセプトとゴール

GitHub からクローン → `.env` に **Gemini API キー**と **AmiVoice appkey** を設定 → ローカルで起動 → ブラウザで面接練習ができる、**完全ローカル・個人開発の面接練習アプリ**。

- 求職者（＝利用者本人）が、選んだ**面接ステージ**（一次／二次／最終）に応じた質問を AI から受け、**音声で回答**する。
- 回答は **AmiVoice リアルタイム音声認識**でライブ字幕化される。
- 多段（レイヤー）LLM が、テーマ選定 → 質問生成 → 回答評価 → 深掘り → フィードバックを行う。
- 履歴はローカル SQLite に保存され、後から見返せる。

### 非ゴール（明確に作らないもの）

- 管理者画面・コーチ向け機能
- 教師データ抽出パイプライン（動画処理・文字起こしバッチ・コーパス）
- クラウド前提のインフラ（外部DB・認証基盤・通知連携など）
- マルチユーザー・認証

### 知識の扱い

- 面接の知識（テーマ・質問・評価軸・深掘り層）は、PREP / STAR など**一般的に知られた面接フレームワーク**と汎用的なソフトウェア構造のみを土台にする。
- 固定の分類体系・コーパス・同梱の知識データファイルは持たない。各レイヤーの中身は LLM が都度生成する（後述の「完全生成型」）。

---

## 2. 技術スタック

| 層 | 採用技術 |
|---|---|
| 言語 | Python 3.11+（uv で管理） |
| Web フレームワーク | FastAPI + uvicorn |
| LLM | Gemini API（`google-genai` SDK、APIキー認証） |
| 音声認識 | AmiVoice リアルタイム音声認識 API（WebSocket） |
| データ型 | Pydantic v2 + StrEnum |
| 永続化 | SQLite（標準ライブラリ `sqlite3` + 薄いストア層） |
| フロントエンド | 素の HTML + CSS + JavaScript（フレームワーク無し）、`AudioWorklet` でマイク録音 |
| テスト/品質 | pytest + ruff + mypy |

依存は最小限に保つ。フロントにビルドツール（npm/webpack 等）を導入せず、静的ファイルをそのまま配信する。

---

## 3. 全体アーキテクチャ

```
┌─────────────────────────────────────────────────────────┐
│ ブラウザ (静的 HTML/JS, モバイル対応)                       │
│   - セッション開始フォーム (職種/希望職種/年代/面接ステージ) │
│   - 質問表示 / 録音ボタン / ライブ字幕 / フィードバック表示  │
│   - AudioWorklet: マイク → 16kHz 16bit mono PCM            │
└───────┬───────────────────────────────────┬──────────────┘
        │ ① WebSocket: PCM フレーム送信          │ ③ REST/SSE: 評価・FB
        ▼                                       ▼
┌─────────────────────────────────────────────────────────┐
│ FastAPI バックエンド (uvicorn)                              │
│   /ws/asr     ② AmiVoice WS へ中継 → 途中/確定結果を push   │
│   /api/...    ③ レイヤーAI オーケストレーション             │
│   store.py    ④ SQLite に履歴保存                          │
└───────┬───────────────────────────────┬──────────────────┘
        │ ② WebSocket (appkey)            │ ③ HTTPS (API key)
        ▼                                 ▼
   AmiVoice リアルタイム API          Gemini API (google-genai)
```

クライアントは AmiVoice / Gemini に直接アクセスしない。**APIキーはすべてサーバ側 `.env` に置き、バックエンドが中継・呼び出す**（キーをブラウザに露出させない）。

---

## 4. ディレクトリ構成

```
interview-trainer/                     # リポジトリ名は仮
├── pyproject.toml
├── uv.lock
├── Makefile                           # make dev / test / lint / format
├── README.md                          # セットアップ手順（§12）
├── .env.example                       # §11 の環境変数
├── .gitignore
├── src/interview_trainer/
│   ├── __init__.py
│   ├── main.py                        # FastAPI app・ルート登録・静的配信
│   ├── config.py                      # Settings（env 読み込み・起動時 fail-fast 検証）
│   ├── schemas.py                     # Pydantic モデル（§7）
│   ├── llm.py                         # Gemini ラッパー（構造化出力/ストリーミング）
│   ├── asr/
│   │   ├── __init__.py
│   │   └── amivoice.py                # AmiVoice リアルタイム WS クライアント（§9）
│   ├── agent/
│   │   ├── __init__.py
│   │   ├── orchestrator.py            # ターン状態機械・レイヤー協調（§6）
│   │   ├── stages.py                  # 面接ステージ定義と着眼点テキスト（§8）
│   │   ├── prompts.py                 # 各レイヤーのシステムプロンプト
│   │   └── layers/
│   │       ├── __init__.py
│   │       ├── theme_planner.py       # Layer 1
│   │       ├── question_selector.py   # Layer 2
│   │       ├── combined_evaluator.py  # Layer 3+4（評価+深掘り判定を1コール）
│   │       └── feedback_generator.py  # Layer 5（ストリーミング）
│   ├── store.py                       # SQLite 永続化
│   └── api/
│       ├── __init__.py
│       ├── sessions.py                # セッション/ターン REST + SSE
│       └── ws.py                      # /ws/asr WebSocket ハンドラ
├── static/
│   ├── index.html
│   ├── app.js                         # UI 制御・WS 接続・録音制御
│   ├── audio-worklet.js               # PCM ダウンサンプリング
│   └── styles.css
└── tests/
    ├── unit/
    │   ├── test_config.py
    │   ├── test_layers.py             # 各レイヤー（Gemini モック）
    │   ├── test_amivoice.py           # WS クライアント（ダミーサーバ）
    │   └── test_store.py
    └── integration/
        └── test_turn_loop.py          # ASR+LLM モックで1ターン～サマリ
```

---

## 5. レイヤーAI（完全生成型）

レイヤーの**構造**を骨格にしつつ、RAG/コーパス参照は持たない。各レイヤーの中身は、プロフィール＋面接ステージ＋一般的な面接フレームワーク（プロンプト本文）から Gemini が生成する。**同梱する知識データファイルは作らない。**

| Layer | モジュール | 役割 | 入力 | 出力 |
|---|---|---|---|---|
| 1. ThemePlanner | `theme_planner.py` | 次に掘るテーマを1つ生成 | profile, stage, 既出テーマ, turn_idx | theme（id, ラベル, 狙い） |
| 2. QuestionSelector | `question_selector.py` | テーマ内の質問文を生成（**1問1論点**。複数の問いを接続詞で連結せず、残りは深掘りに委ねる） | profile, stage, theme, 既出質問 | question（text, evaluation_dimensions） |
| 3+4. CombinedEvaluator | `combined_evaluator.py` | 二層ルーブリックで評価＋深掘り要否/狙う層を**1 LLM コール**で | question, transcript, stage, current_depth, current_layer | evaluation（思考/表現フレーム別）＋ next_layer ＋ (followup_question or None) |
| 5. FeedbackGenerator | `feedback_generator.py` | フィードバック文を**ストリーミング**生成（思考/表現を切り分けて講評） | question, transcript, evaluation, followups, stage | markdown（末尾に「次に意識すべきこと」） |

### 評価ルーブリック: 思考フレーム／表現フレームの二層

固定の分類体系は持たない。面接・コーチングで一般に知られた**二層の枠組み**を汎用的に記述し、プロンプト本文として持つ。回答を「中身の捉え方」と「伝え方」に分けて評価することで、フィードバックが「考え方の問題か／伝え方の問題か」を切り分けられる。

| フレーム | 意味 | 評価軸（既定例） |
|---|---|---|
| **思考フレーム**（中身の捉え方） | 質問意図の受け取り方・自己経験の意味づけ | 質問意図の理解／経験の意味づけ・解像度／論点の一貫性 |
| **表現フレーム**（伝え方） | 構造・語り口・裏付け | 結論先出し（PREP/STAR の型）／定量根拠／簡潔さ |

`CombinedEvaluator` は各軸について所属フレーム（thinking / expression）と `achieved`（満たした）/ `gap`（不足）を返し、弱点が**どちらのフレーム由来か**を明示する（弱点ラベルは汎用的な言葉で都度生成する）。`needs_followup` も同時に構造化出力する。

> 注: 軸名はあくまで汎用例。`stages.py` のステージ着眼点（§8）に応じて重み付けを変える（例: FINAL では思考フレーム＝動機の意味づけを重視）。

### 深掘りルール: 層を下げるラダリング

深掘りは回数だけでなく**狙う層**を持つ。事実確認から動機の核へと段階的に降りていく、心理面接・コーチングで一般的なラダリングの枠組みを踏襲する。

| 層 | `FollowupLayer` | 狙い |
|---|---|---|
| **表層** | `SURFACE` | 事実・経緯の確認（何を・いつ・どれだけ） |
| **中層** | `REASON` | 理由・背景・判断の根拠（なぜそうした） |
| **本質層** | `CORE` | 動機・価値観・意思決定の核（何を大事にしているか） |

- `MAX_FOLLOWUP_DEPTH = 2`（1ターンあたり最大2回）。深掘りのたびに**一段深い層**を狙う（表層→中層→本質層）。
- `CombinedEvaluator` は `needs_followup` と併せて「次に狙う層」と、その層に向けた深掘り質問を返す。
- LLM の `needs_followup` を Python 側でも軽く検証（例: `gap` 軸が2つ以上なら深掘り継続）。
- 面接ステージと連動: 最終面接（FINAL）ほど早く本質層へ降りる、一次（FIRST）は表層〜中層中心、といった指針を `stages.py` で与える（§8）。
- 深掘り質問は**ユーザーの実回答テキストに密着**させて生成する（汎用テンプレ語彙の流用を避ける指示をプロンプトに含める）。

---

## 6. オーケストレーション（ターン状態機械）

`orchestrator.py` がセッション進行を管理する。状態は明示的な enum（`TurnPhase`）で表現する。

```
SESSION_START
  └─→ (ThemePlanner → QuestionSelector) ─→ SHOW_QUESTION
SHOW_QUESTION ─(録音開始)→ RECORDING ─(録音停止/確定)→ EVALUATING
EVALUATING ─(needs_followup & depth<2)→ SHOW_FOLLOWUP ─→ RECORDING …
EVALUATING ─(深掘り終了)→ GENERATING_FEEDBACK ─→ SHOW_FEEDBACK
SHOW_FEEDBACK ─(turn < max_turns)→ 次ターン（ThemePlanner …）
SHOW_FEEDBACK ─(turn == max_turns)→ SESSION_SUMMARY → DONE
```

- **冒頭質問の固定は廃止**。turn 1 から ThemePlanner/QuestionSelector がステージに応じた質問を生成する（理由は §8）。
- 深掘りループでは `current_layer`（表層→中層→本質層、§5）を持ち回り、`SHOW_FOLLOWUP` のたびに一段深い層を狙う。
  - 主質問の評価はステージ依存の**起点層**（`stages.anchor_layer`: FIRST/SECOND=表層、FINAL=中層）を基準にし、初回深掘りは「起点層の一段下」を狙う（例: FIRST は表層→初回深掘り=中層→本質層）。FINAL は起点を中層に置くことで早めに本質層へ降りる（§8）。
- `max_turns` 既定 5（設定可能）。ステージは質問内容・深さ・評価観点に効かせ、ターン数自体は縛らない。**セッション開始時に `POST /api/sessions?max_turns=N` でそのセッションのターン数を上書きできる**（短時間練習向け。1〜起動時既定上限にクランプ）。
- 各ターン確定時に SQLite へ保存。サーバ再起動後も `GET /api/sessions/{id}` で履歴を閲覧可能（**進行中ターンの一時状態はメモリ保持**。フェーズ4では再起動後に未確定ターンの再開はしない＝確定済みターンの復元・閲覧のみ）。

---

## 7. データモデル（schemas.py）

```python
class InterviewStage(StrEnum):
    FIRST = "first"     # 一次面接
    SECOND = "second"   # 二次面接
    FINAL = "final"     # 最終面接

class Theme(BaseModel):               # Layer 1 (ThemePlanner) の出力
    id: str                           # 短い識別子（例: motivation）
    label: str                        # 人間可読のテーマ名
    aim: str                          # 狙い（このテーマで何を掘るか）

class Question(BaseModel):            # Layer 2 (QuestionSelector) の出力
    text: str                         # 面接官が発する質問文
    evaluation_dimensions: list[str]  # この質問で見る評価観点（汎用・生成）

class CandidateProfile(BaseModel):
    job_category: str                 # 現職（例: エンジニア）
    target_job_category: str | None   # 希望職種（例: PM）
    age_range: str | None             # 例: 30代前半
    target_company: str | None        # 任意
    interview_stage: InterviewStage   # 必須

class FrameKind(StrEnum):
    THINKING = "thinking"       # 思考フレーム（中身の捉え方）
    EXPRESSION = "expression"   # 表現フレーム（伝え方）

class FollowupLayer(StrEnum):
    SURFACE = "surface"   # 表層: 事実・経緯
    REASON = "reason"     # 中層: 理由・背景
    CORE = "core"         # 本質層: 動機・価値観

class EvaluationAxis(BaseModel):
    name: str
    frame: FrameKind                  # thinking / expression のどちらに属するか
    achieved: bool
    comment: str

class Evaluation(BaseModel):
    axes: list[EvaluationAxis]
    weak_pattern_labels: list[str]    # 汎用的な言葉で都度生成する
    needs_followup: bool
    next_layer: FollowupLayer | None  # 次に狙う深掘り層（表層→中層→本質層）
    followup_question: str | None

class Followup(BaseModel):
    layer: FollowupLayer              # この深掘りが狙った層
    question: str
    transcript: str
    evaluation: Evaluation | None

class Turn(BaseModel):
    idx: int
    theme: str
    question: str
    transcript: str
    evaluation: Evaluation
    followups: list[Followup]
    feedback: str

class Session(BaseModel):
    id: str
    profile: CandidateProfile
    max_turns: int = 5
    turns: list[Turn]
    status: str                       # in_progress / completed
    created_at: str                   # ISO8601（呼び出し側で付与）
```

---

## 8. 面接ステージの扱い

### 設計判断: 固定質問を廃止する理由

「1ターン目=自己紹介／2ターン目=転職理由」のように冒頭質問をハードコードする方式も考えられるが、本アプリは完全生成型なのでその必要がない。

実際の面接では、自己紹介・転職理由が全ステージ共通で冒頭に来るわけではない。よって**ハードコードの固定質問は持たず、冒頭質問も含めてステージに応じて生成**する。

### ステージ別の着眼点（`stages.py` に汎用記述）

各ステージの典型像を**数行のプロンプト用テキスト**として持つ（別データファイルではなく、PREP/STAR や評価軸と同様プロンプト本文として注入する）。

| ステージ | 面接官像 | 主眼 | 冒頭の典型 | 深掘りの到達層（§5） |
|---|---|---|---|---|
| FIRST（一次） | 人事/現場担当 | 経歴・スキルの事実確認、転職理由の整合 | 自己紹介・職務要約から入るのが自然 | 表層〜中層中心 |
| SECOND（二次） | 現場責任者/マネージャ | 実績の再現性・具体性、現場適合 | 簡潔な経歴確認 → 実績深掘り | 中層中心、必要に応じ本質層 |
| FINAL（最終） | 役員クラス | 志望動機・価値観/ビジョン適合・入社意思 | 自己紹介は省略、動機と意思決定の核心 | 早めに本質層へ |

`interview_stage` は ThemePlanner / QuestionSelector / CombinedEvaluator / FeedbackGenerator の**全レイヤーに渡す**。評価の重み付け（思考／表現フレームのどちらを重視するか）、深掘りで狙う層（表層→中層→本質層のどこまで降りるか）、フィードバックの観点をステージに連動させる（例: FINAL では表現の精緻さより**思考フレーム＝動機・価値観の意味づけ**を重視し、早めに本質層へ）。

---

## 9. AmiVoice リアルタイム連携（コンテストの主役機能）

> ✅ **公式仕様で確認済み（フェーズ5着手時に確定）。** 以下のエンドポイント・コマンド書式・音声フォーマット文字列・接続エンジン・イベント種別は AmiVoice Cloud Platform 公式ドキュメント（docs.amivoice.com）で確認した実測仕様。出典は本節末尾。実 appkey での疎通最終確認は別途。

### AmiVoice WebSocket プロトコル（公式・確定仕様）

- **エンドポイント**: `wss://acp-api.amivoice.com/v1/nolog/`（ログ無し・既定）または `wss://acp-api.amivoice.com/v1/`（ログ有り）。
- **開始コマンド（s、テキストフレーム）**: `s <audio_format> <grammar_file_names> authorization=<APPKEY>`
  - 生 16kHz/16bit/mono リトルエンディアン PCM の `audio_format` は **`LSB16K`**（`16K` は WAV 等ヘッダ付きファイル用なので生PCMには使わない）。
  - 汎用日本語の `grammar_file_names` は **`-a-general`**。
  - 例: `s LSB16K -a-general authorization=XXXX keepFillerToken=1`。追加パラメータ（`resultUpdatedInterval=1000` 等）は空白区切りで付与可。
  - **`keepFillerToken=1`（既定で付与）**: フィラー（「えーと」「あのー」等の不要語）の自動除去を抑止する。面接練習では言い淀みも評価対象（表現フレームの簡潔さ）にしたいので有効化する。残されたフィラーは結果テキスト中で半角 `%` に囲まれて届く（例: `%えーと%本日は`）ため、表示前に `%` を除去して地の文へ戻す。
- **音声データ（p、バイナリフレーム）**: 先頭1バイトに `'p'`（0x70）を付け、後ろに生PCMを連結（`b'p' + pcm`）。
- **終了コマンド（e、テキストフレーム）**: `e` の1文字。
- **サーバ→クライアントのイベント（テキスト、先頭1文字で種別）**:
  - `S` / `E`: 発話区間の開始 / 終了、`C`: 認識処理開始、`G`: 付加情報（任意機能）
  - **`U`**: 認識**途中結果**（interim）。`U ` の後ろの JSON の `text`（末尾に "..." が付く）が暫定字幕。
  - **`A`**: 認識**確定結果**（final）。`A ` の後ろの JSON の `text` が確定テキスト。`code`/`message` が空文字なら成功、非空ならエラー。
  - `s` / `p` / `e`: 各コマンドのエコー応答（成功時は同じ文字、失敗時は文字＋エラーメッセージ）。

### 役割分担

- **ブラウザ側**: `getUserMedia` でマイク取得 → `AudioWorklet`（`audio-worklet.js`）で 16kHz / 16bit / mono の PCM（Int16）にダウンサンプリング → `/ws/asr` へバイナリフレーム送信。途中/確定の文字起こしを受信して画面にライブ表示。（フロント実装はフェーズ6）
- **バックエンド `asr/amivoice.py`**: ブラウザからの WS を受け、AmiVoice のリアルタイム WS へ中継する。
  - 接続時に開始コマンド（`LSB16K` ＋ `-a-general` ＋ `authorization=<AMIVOICE_APPKEY>` ＋ `keepFillerToken=1`）を送信。
  - ブラウザから来た PCM フレームを `b'p' + pcm` として転送。
  - 認識結果の `text` からフィラーマーカ（半角 `%`）を除去して中継。
  - 録音終了で終了コマンド `e` を送信。
  - AmiVoice からの `U`（途中結果）と `A`（確定結果）をパースし、自前プロトコルの JSON でブラウザへ push。
- **APIキーはサーバ側のみ**。ブラウザは AmiVoice に直接つながない。

### 役割分担

- **ブラウザ側**: `getUserMedia` でマイク取得 → `AudioWorklet`（`audio-worklet.js`）で 16kHz / 16bit / mono の PCM（Int16）にダウンサンプリング → `/ws/asr` へバイナリフレーム送信。途中/確定の文字起こしを受信して画面にライブ表示。
- **バックエンド `asr/amivoice.py`**: ブラウザからの WS を受け、AmiVoice のリアルタイム WS へ中継する。
  - 接続時に開始コマンド（音声フォーマット指定＋接続エンジン＋`authorization=<AMIVOICE_APPKEY>`）を送信。
  - ブラウザから来た PCM フレームを音声データパケットとして転送。
  - 録音終了で終了コマンドを送信。
  - AmiVoice からの**途中結果**（発話中の暫定テキスト）と**確定結果**（確定テキスト＋信頼度等）を JSON でブラウザへ push。
- **APIキーはサーバ側のみ**。ブラウザは AmiVoice に直接つながない。

### フロント↔バックエンドの WS メッセージ（自前プロトコル）

```
ブラウザ → サーバ:
  { "type": "start" }            // セッション/ターン開始
  <binary PCM frames>            // 音声データ
  { "type": "stop" }             // 録音終了

サーバ → ブラウザ:
  { "type": "interim", "text": "..." }   // 途中結果（ライブ字幕）
  { "type": "final",   "text": "..." }   // 確定結果
  { "type": "error",   "message": "..." }
```

確定テキストはフロントが保持し、録音停止後に REST（§10）へ送って評価へ進む。

### 出典（公式ドキュメント）

- WebSocket エンドポイント / プロトコル概要: <https://docs.amivoice.com/en/amivoice-api/manual/reference-websocket/>
- コマンドとイベント（s/p/e、S/E/C/U/A/G）: <https://docs.amivoice.com/en/amivoice-api/manual/websocket-interface-command-and-response/>
- 音声フォーマット文字列（`LSB16K` 等）: <https://docs.amivoice.com/en/amivoice-api/manual/audio-format/>
- 接続エンジン（`-a-general` 等）: <https://docs.amivoice.com/en/amivoice-api/manual/engines/>
- フィラー除去の抑止（`keepFillerToken`）: <https://docs.amivoice.com/en/amivoice-api/manual/filler-word-removal/>
- A パケット（確定結果 JSON）: <https://docs.amivoice.com/en/amivoice-api/manual/reference-websocket-a-event-packet/>
- U パケット（途中結果 JSON）: <https://docs.amivoice.com/en/amivoice-api/manual/reference-websocket-u-event-packet/>

### 要確認（実 appkey での実測で最終確定する）

- 生PCMストリームのフォーマット文字列は `LSB16K`（実機で最終確認）。
- `U `/`A ` のフレーミング（先頭文字＋半角スペース＋JSON）の実フレームでのスペース/改行有無。
- `p` コマンドのチャンクサイズ上限（公式例は約32000バイト。実運用は数KB〜十数KBで連続送信）。

---

## 10. API 仕様

### REST（`api/sessions.py`）

| メソッド | パス | 役割 |
|---|---|---|
| POST | `/api/sessions` | セッション作成。body: `CandidateProfile`。返り: `session_id` ＋初回 theme/question |
| POST | `/api/sessions/{id}/answer` | 回答提出。body: `{ turn_idx, transcript }`。返り: `evaluation`（＋ followup_question or 次質問の合図） |
| POST | `/api/sessions/{id}/feedback` | フィードバック生成。**SSE ストリーム**で markdown を逐次返す |
| GET | `/api/sessions/{id}` | セッション全体（履歴・サマリ）取得 |
| GET | `/api/sessions` | セッション一覧（履歴閲覧） |

### WebSocket（`api/ws.py`）

| パス | 役割 |
|---|---|
| `/ws/asr` | §9 の音声中継 |

フィードバックは SSE（`text/event-stream`）でストリーミングし、フロントは逐次描画する。

#### 実装メモ（フェーズ4で確定した具体形）

レスポンスの具体スキーマ（`api/sessions.py` / `agent/orchestrator.py`）:

- `POST /api/sessions` → `CreatedSession`: `{ session_id, max_turns, turn: { turn_idx, theme, question } }`
- `POST /api/sessions/{id}/answer` → `AnswerOutcome`: `{ needs_followup, evaluation, followup_question, next }`。`next` は `"followup"`（深掘り質問が `followup_question` に入る／同じ `turn_idx` で再度 answer を呼ぶ）か `"feedback"`（feedback へ進む合図）。
- `POST /api/sessions/{id}/feedback` → SSE。各トークンは `data: {"text": "..."}`、ストリーム末尾に `event: done` で `{ status, has_next, next_turn }` を送る。`done` を受けたらクライアントは GET で次の質問（`pending`）を取得する。確定時にターンを永続化し、次ターンの質問生成 or 完了（`status="completed"`）へ遷移する。
- `GET /api/sessions/{id}` → `{ session, pending }`。`pending` は未回答の主質問（`{ turn_idx, theme, question }`）。再起動後・完了後は `null`。
- 異常系: 未知の `session_id` は 404、状態遷移上ありえない操作（順序違反・確定前 feedback 等）は 409。

---

## 11. 設定（.env.example）

```bash
# === 必須 ===
GEMINI_API_KEY=your-gemini-api-key          # Google AI Studio で発行
AMIVOICE_APPKEY=your-amivoice-appkey         # AmiVoice 開発者コンソールで発行

# === 任意（既定値あり） ===
# 注: dotenv は空値行（KEY=）の末尾インラインコメントを値として拾うことがあるため、
# 値を空にしたい行にはコメントを付けない（コメントは別行に書く）。config.py 側でも
# `#` 始まりの値は空扱いにフォールバックして二重に防御する。
# 使用モデル（無料/前払い枠で確実に動かすなら gemini-2.5-flash 推奨）
GEMINI_MODEL=gemini-2.5-flash
# AmiVoice WebSocket エンドポイント（空なら既定: wss://acp-api.amivoice.com/v1/nolog/）
AMIVOICE_WS_ENDPOINT=
# 接続エンジン（空なら既定: -a-general）
AMIVOICE_ENGINE=
DB_PATH=./data/interview_trainer.db
MAX_TURNS=5
SAVE_RECORDINGS=false
HOST=127.0.0.1
PORT=8000
```

`config.py` は起動時に**必須キーの存在を検証**し、欠落していれば明確なメッセージで即終了する（fail-fast）。

---

## 12. セットアップ（README の骨子）

前提: Python 3.11+、[uv](https://docs.astral.sh/uv/)、Gemini API キー、AmiVoice appkey。

```bash
git clone <repo-url> && cd interview-trainer
uv sync
cp .env.example .env
# .env を編集し GEMINI_API_KEY と AMIVOICE_APPKEY を設定

uv run uvicorn interview_trainer.main:app --reload
# ブラウザで http://127.0.0.1:8000 を開く
```

開発コマンド（Makefile）:

```bash
make dev      # uvicorn --reload で起動
make test     # pytest
make lint     # ruff check + mypy
make format   # ruff format
```

---

## 13. エラー処理

| 事象 | 対応 |
|---|---|
| APIキー未設定 | 起動時に `config.py` が明確なメッセージで停止（fail-fast） |
| AmiVoice WS 切断/タイムアウト/エラー | フロントに `error` を通知。**手入力テキストのフォールバック**で回答提出を継続可能にする |
| マイク権限拒否 | UI で案内し、手入力フォールバックへ誘導 |
| Gemini エラー/レート制限 | 一時的失敗（5xx・ネットワーク等）は指数バックオフで数回リトライ。非一時的失敗（4xx: 認証・権限・モデル名不正・クレジット切れ）は**即諦めて**平易なエラー表示。実エラーはサーバログに出力 |
| 長すぎる回答 | AmiVoice はストリーミングで処理。セッション全体の上限は `max_turns` で制御 |
| サーバ再起動 | 進行中セッションは SQLite から復元・閲覧可能 |

---

## 14. テスト戦略

- **Unit**
  - 各レイヤー: Gemini をモックし、構造化出力をスタブ化して入出力契約を検証。
  - `asr/amivoice.py`: ダミー WS サーバを立て、開始コマンド送信・PCM 転送・途中/確定結果のパースを検証。
  - `store.py`: セッション/ターンの CRUD と再読込。
  - `config.py`: 必須キー欠落時の fail-fast。
- **Integration**
  - `test_turn_loop.py`: ASR と LLM をモックし、セッション開始 → 質問 → 回答 → 評価 → 深掘り → フィードバック → サマリの状態遷移と DB 書き込みを検証。
- **フロント**: 最小限。手動確認用チェックリスト（録音→ライブ字幕→評価→FB）を README に記載。

---

## 15. スコープ外の機能（あえて作らないもの）

このアプリは「自端末で完結する簡易な面接練習」に絞る。以下は**意図的に持たない**:

- 教師データ抽出パイプライン（動画取り込み・文字起こしバッチ・コーパス構築・クラスタリング）
- RAG / embedding 検索、同梱の知識データファイル
- 管理者画面・認証基盤・トークン発行・マルチユーザー
- クラウド前提の永続化（外部DB・オブジェクトストレージ）→ ローカル SQLite に一本化
- 通知連携・予算ガードなどの運用機能

**軸にするのは「レイヤーAIで段階的に面接を進める」というアーキテクチャの考え方**で、知識は LLM が都度生成する。

---

## 16. Zenn 記事の見せ場

タイトル案: 「AmiVoice リアルタイム認識 × レイヤー型 LLM で作る、完全ローカルの面接練習アプリ」

訴求ポイント:

1. **AmiVoice の日本語ライブ字幕** — 話しながら文字起こしされる体験を主役に。
2. **多段（レイヤー）LLM 設計** — テーマ→質問→評価→深掘り→フィードバックを役割分担する構造の面白さ。
3. **面接ステージ対応** — 一次/二次/最終で質問・評価観点が変わる。
4. **完全ローカル / OSS** — クローンして APIキー2本でそのまま動く再現性。

---

## 17. 実装フェーズ（推奨ロードマップ）

「全部いっぺんに」ではなく、**依存順に縦スライスで段階実装し、各フェーズに検証ゴールを置く**。AmiVoice リアルタイムは最難関かつ仕様が「要確認」（§9）なので**後段に回し、先にテキストのみでエンドツーエンドを通す**（フェーズ4）。各フェーズ＝1セッション/1PR を目安にする。

| # | 内容 | 完了の検証ゴール |
|---|---|---|
| 1 | スキャフォールド: uv/pyproject、`config.py`（fail-fast）、`schemas.py`、Makefile、`.env.example`、FastAPI 骨組み＋静的配信 | `make dev` でページが開く・`make lint` 通過 |
| 2 | Gemini ラッパー（`llm.py`）＋ ThemePlanner / QuestionSelector | プロフィール＋ステージから質問が生成される（Gemini モックのテスト＋実キーで疎通） |
| 3 | CombinedEvaluator（思考/表現フレーム＋層ラダリング）＋ FeedbackGenerator | transcript を渡すと構造化評価＋FB ストリームが返る（モックでテスト） |
| 4 | SQLite store ＋ REST/SSE ＋ orchestrator 状態機械（**テキスト入力で**） | curl で「開始→質問→回答→評価→深掘り→FB→サマリ」が音声なしで一周 |
| 5 | AmiVoice（`asr/amivoice.py`）＋ `/ws/asr` 中継 | サーバ経由でマイク→ライブ字幕が出る |
| 6 | フロント（AudioWorklet・WS・UI）を稼働中のバックエンドに配線 | ブラウザで音声セッション完走 |
| 7 | 仕上げ: エラー/フォールバック、履歴閲覧、README、手動チェックリスト | クローン手順どおりに別環境で動く |

### フェーズ進捗（このチェックリストが進捗の単一の源）

各フェーズを完了したセッションは、検証ゴールを満たし `make test` を通したうえで、対応するチェックを埋めて**この設計書ごとコミット**する。次セッションはここを見て続きから着手する。

- [x] フェーズ1: スキャフォールド（`make dev` でページ表示・`make lint` 通過）
- [x] フェーズ2: Gemini ラッパー＋ThemePlanner/QuestionSelector（質問生成を確認）
- [x] フェーズ3: CombinedEvaluator＋FeedbackGenerator（構造化評価＋FBストリーム）
- [x] フェーズ4: SQLite＋REST/SSE＋orchestrator（**テキストのみで一周**）
- [x] フェーズ5: AmiVoice＋`/ws/asr` 中継（マイク→ライブ字幕）
- [x] フェーズ6: フロント配線（ブラウザで音声セッション完走）
- [x] フェーズ7: 仕上げ（クローン手順どおり別環境で動く）

### 進め方の原則

- **フェーズ4でテキストのみの完動を作る**。ここまでで多段 LLM 設計の価値はすべて検証でき、音声（フェーズ5以降）は後付けの差し替えになる。
- **外部依存は必ずモック**してレイヤーごとに pytest を書く（Gemini / AmiVoice）。
- **フェーズ5の前に §9 の「要確認」を潰す**: AmiVoice 公式ドキュメントで接続コマンド・音声フォーマット文字列・イベント種別を確認し、§9 を実測仕様に更新してから実装する。
- 詰まりやすい箇所（ブラウザの 16kHz PCM ダウンサンプリング、AmiVoice の音声フレーム送出フォーマット）は、**最小の疎通スクリプト（録音→AmiVoice→確定テキストを print）**を先に1本作って切り分ける。
- **設計と実装がズレたら設計書側も更新**し、本ドキュメントを真実の源として保つ。
