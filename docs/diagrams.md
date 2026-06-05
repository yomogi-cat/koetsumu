# 図解（シーケンス / ユースケース / アクティビティ）

面接練習AI ローカル版（AmiVoice × レイヤーLLM）の構造と振る舞いを 3 つの図で示す。
すべて [Mermaid](https://mermaid.js.org/) 記法。Zenn はコードブロックの言語に `mermaid` を
指定するとそのまま図として描画されるので、記事へコピペで貼れる。実装（`agent/orchestrator.py`
の状態機械・`MAX_FOLLOWUP_DEPTH=2`・層ラダリング・`/ws/asr` 中継・手入力フォールバック）に
対応している。

---

## 1. シーケンス図（1ターンの流れ）

セッション開始から「音声回答 → 評価 → 深掘り → フィードバック → 次ターン/サマリ」までの
コンポーネント間のやり取り。APIキーはサーバ側に閉じ、ブラウザは AmiVoice / Gemini に直接
つながらない。

```mermaid
sequenceDiagram
    actor U as 求職者(ブラウザ)
    participant F as FastAPI
    participant O as Orchestrator
    participant G as Gemini API
    participant AV as AmiVoice
    participant DB as SQLite

    Note over U,DB: セッション開始
    U->>F: POST /api/sessions (profile)
    F->>O: create_session(profile)
    O->>G: ThemePlanner / QuestionSelector
    G-->>O: theme / question
    O->>DB: save(session)
    O-->>F: CreatedSession
    F-->>U: 質問を表示

    Note over U,AV: 音声回答(ライブ字幕) ※失敗時は手入力へ
    U->>F: WS /ws/asr {type:start}
    F->>AV: s LSB16K -a-general authorization=APPKEY
    loop 録音中
        U->>F: PCMフレーム(binary)
        F->>AV: 'p' + pcm
        AV-->>F: U(途中結果)
        F-->>U: {interim} ライブ字幕
    end
    U->>F: {type:stop}
    F->>AV: e
    AV-->>F: A(確定結果)
    F-->>U: {final} 確定テキスト

    Note over U,DB: 回答 → 評価 → 深掘り判定
    U->>F: POST /sessions/{id}/answer (transcript)
    F->>O: submit_answer
    O->>G: CombinedEvaluator.evaluate
    G-->>O: 評価(思考/表現フレーム) + 深掘り判定
    O-->>F: AnswerOutcome

    alt needs_followup かつ 深掘り可能（残り回数あり・本質層未満）
        F-->>U: 深掘り質問を表示
        Note over U,F: 一段深い層で再び録音/回答（ループ）
    else 深掘り終了
        Note over U,DB: フィードバック(SSE)
        U->>F: POST /sessions/{id}/feedback
        F->>O: stream_feedback
        O->>G: FeedbackGenerator.stream
        loop トークン逐次
            G-->>O: チャンク
            O-->>F: チャンク
            F-->>U: data: {text}
        end
        F->>O: finalize_turn(feedback)
        O->>DB: save(session)
        O-->>F: 次ターン or 完了
        F-->>U: event: done
    end
```

---

## 2. ユースケース図

主アクターは求職者（利用者本人）。AmiVoice / Gemini は外部システムとして関与する。点線は
`«include»`（そのユースケースの実行に必ず含まれる）を表す。

```mermaid
graph LR
    user(("求職者"))

    subgraph App["面接練習アプリ（完全ローカル）"]
        uc1(["セッションを開始する"])
        uc2(["質問を受ける"])
        uc3(["音声で回答する<br/>（ライブ字幕）"])
        uc4(["手入力で回答する<br/>（フォールバック）"])
        uc5(["評価を確認する<br/>（思考/表現フレーム）"])
        uc6(["深掘り質問に答える"])
        uc7(["フィードバックを見る"])
        uc8(["過去の履歴を閲覧する"])
    end

    av[/"AmiVoice<br/>音声認識"/]
    gm[/"Gemini<br/>レイヤーLLM"/]

    user --- uc1
    user --- uc2
    user --- uc3
    user --- uc4
    user --- uc5
    user --- uc6
    user --- uc7
    user --- uc8

    uc3 -. include .-> av
    uc1 -. include .-> gm
    uc2 -. include .-> gm
    uc5 -. include .-> gm
    uc6 -. include .-> gm
    uc7 -. include .-> gm
```

---

## 3. アクティビティ図（ターン状態機械）

`orchestrator.py` の `TurnPhase` 状態遷移に対応。深掘りは「層を一段ずつ下げる」ラダリングで、
最大 2 回（`MAX_FOLLOWUP_DEPTH`）または本質層に達したら打ち切る。`max_turns` 到達でサマリへ。

```mermaid
flowchart TD
    start([開始]) --> form["プロフィール / 面接ステージを入力"]
    form --> gen["テーマ生成 → 質問生成<br/>(ThemePlanner / QuestionSelector)"]
    gen --> show["質問を表示"]

    show --> mic{"マイク使用可？"}
    mic -- "はい" --> rec["録音 → ライブ字幕 → 確定テキスト<br/>(/ws/asr → AmiVoice)"]
    mic -- "いいえ / 失敗" --> manual["回答テキストを手入力<br/>(フォールバック)"]
    rec --> submit["回答を提出"]
    manual --> submit

    submit --> eval["二層ルーブリックで評価<br/>(CombinedEvaluator)"]
    eval --> dec{"深掘りが必要？<br/>かつ depth &lt; 2<br/>かつ 本質層未満"}
    dec -- "はい" --> deeper["一段深い層の深掘り質問を生成<br/>(表層→中層→本質層)"]
    deeper --> show
    dec -- "いいえ" --> fb["フィードバックを生成<br/>(FeedbackGenerator, SSE)"]

    fb --> save["ターンを確定して保存<br/>(SQLite)"]
    save --> turns{"確定ターン数 == max_turns？"}
    turns -- "いいえ" --> gen
    turns -- "はい" --> summary["サマリ（全ターン履歴）を表示"]
    summary --> done([終了])
```
