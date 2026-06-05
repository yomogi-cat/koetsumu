---
title: "AmiVoice リアルタイム認識 × レイヤー型 LLM で作る、声で練習する面接アプリ"
emoji: "🎙"
type: "tech"
topics: ["amivoice", "音声認識", "gemini", "fastapi", "python"]
published: false
---

> 本記事は [Zenn AmiVoice 春のコンテスト（zennfes-spring-2026-amivoice）](https://zenn.dev/contests/zennfes-spring-2026-amivoice) への応募記事です。

## TL;DR

- **AmiVoice のリアルタイム音声認識**で、話しながら字幕が出る面接練習アプリを作りました。
- 質問生成 → 評価 → 深掘り → フィードバックを、**役割分担した多段（レイヤー）LLM**が回します。
- **完全ローカル / OSS**。`git clone` して APIキー2本（Gemini / AmiVoice）を書くだけで動きます。
- **LLM の自由度を Python 側のガードレールで縛る設計**。

## 解きたかった課題：面接練習は「声」でないと意味がない

転職・就職の面接対策で、想定問答をテキストで書いて満足してしまうことはないでしょうか。でも本番は声です。頭で完璧に組み立てても、**いざ口に出すと詰まる・話が長い・結論が後回しになる**。この「書ける」と「話せる」のギャップは、実際に声に出してみないと埋まりません。

そこで、**声で答えると AI 面接官が深掘りしてフィードバックをくれる**ローカルアプリを作りました。流れはこうです。

1. 現職・希望職種・面接ステージ（一次／二次／最終）・質問数を選んでセッション開始。
2. AI 面接官が質問 → **録音して声で回答**。話している最中からライブ字幕が出ます。
3. 回答が「**考え方の問題か／伝え方の問題か**」に切り分けて評価され、必要に応じて深掘り質問が来ます。
4. 深掘りが終わると、フィードバックが**ストリーミング**で流れます。
5. 指定ターン数を繰り返し、最後に全ターンの振り返りサマリ。履歴はローカル SQLite に残ります。

「ちょっとだけ練習」したい日のために**質問数は1〜5問から選べる**ようにしてあります。

## なぜ AmiVoice か

面接の回答は日本語で、「えーと」「その、つまり」といった言い淀みが入ります。**日本語のリアルタイム認識**で、WebSocket が途中結果を逐次返してくれるのが、面接練習という用途にぴったりでした。

- **途中結果（`U` パケット）＝ライブ字幕**。話しながら文字が出ることで「今どう喋っているか」が可視化される。
- **確定結果（`A` パケット）＝回答テキスト**。録音停止後そのまま評価へ渡せる。
- 生 PCM を WebSocket に流すだけのシンプルなプロトコルで、バックエンドが薄い中継層で済む。

## アーキテクチャ：自端末で完結する簡易な仕組み

設計の起点は「**自分の端末だけで完結する、簡易な仕組みにしたい**」でした。クラウドにデプロイせず、クローンして手元で動かすだけ。アカウントもDBサーバもいらない、という割り切りです。

ローカル完結を選ぶと、おまけで**セキュリティが一番ラクになる**という効果もあります。ブラウザが AmiVoice / Gemini に直接つなぐと appkey が露出しますが、手元のバックエンドを薄い中継にしてそこに鍵を閉じ込めれば、外に出すものが何もありません。構成は ブラウザ ⇄ ローカルのバックエンド ⇄ AmiVoice / Gemini の三段です。

> ここでいう「バックエンド」は、`make dev`（実体は `uvicorn`）が手元のPCで `127.0.0.1:8000` に立てる**ローカルサーバ**です。外部にホスティングするわけではなく、同じPCの中でブラウザとサーバープロセスが同居しているだけ、と捉えてください。

```
┌──────────────────────────────────────────────┐
│ ブラウザ (素の HTML/JS, AudioWorklet)          │
│   マイク → 16kHz/16bit/mono PCM → /ws/asr      │
└───────┬───────────────────────┬───────────────┘
        │ ① WebSocket: PCM        │ ③ REST/SSE: 評価・FB
        ▼                         ▼
┌──────────────────────────────────────────────┐
│ FastAPI バックエンド（手元の uvicorn）          │
│   /ws/asr  ② AmiVoice WS へ中継 → 字幕を push   │
│   /api/... ③ レイヤーLLM オーケストレーション   │
│   store.py ④ SQLite に履歴保存                  │
└───────┬───────────────────────┬───────────────┘
        │ ② WebSocket (appkey)    │ ③ HTTPS (api key)
        ▼                         ▼
   AmiVoice リアルタイムAPI    Gemini API
```

appkey も Gemini キーも**サーバ側 `.env` だけ**に置き、ブラウザには一切渡しません。永続化も外部DBではなくローカルの SQLite ファイル1つ。これで「クローンして鍵2本を書けば、自分のPCの中だけで完結する」状態になります。

## AmiVoice 連携の実装

### プロトコル（公式仕様）

AmiVoice の WebSocket は、テキストのコマンドとバイナリの音声を混ぜて送ります。

- **開始**（テキスト）: `s <audio_format> <grammar> authorization=<APPKEY>`
  - 生 16kHz/16bit/mono リトルエンディアン PCM の `audio_format` は **`LSB16K`**
  - 汎用日本語エンジンは **`-a-general`**
  - 例: `s LSB16K -a-general authorization=XXXX`
- **音声**（バイナリ）: 先頭1バイトに `'p'`（0x70）を付け、後ろに生 PCM を連結（`b'p' + pcm`）
- **終了**（テキスト）: `e` の1文字
- **受信イベント**（先頭1文字で種別）: **`U`**=途中結果 / **`A`**=確定結果（`code`/`message` が空なら成功）/ それ以外は無視

### 中継クライアントはこれだけ

```python
DEFAULT_ENDPOINT = "wss://acp-api.amivoice.com/v1/nolog/"
DEFAULT_AUDIO_FORMAT = "LSB16K"   # 16kHz/16bit/mono リトルエンディアン 生PCM
DEFAULT_ENGINE = "-a-general"     # 汎用日本語

class AmiVoiceClient:
    async def start(self) -> None:
        cmd = f"s {self._audio_format} {self._engine} authorization={self._appkey}"
        await self._ws.send(cmd)
        resp = await self._ws.recv()
        text = resp.decode() if isinstance(resp, bytes | bytearray) else str(resp)
        if text[:1] == "s" and text[1:].strip():   # "s <error>" は失敗
            raise AmiVoiceError(text[1:].strip())

    async def send_audio(self, pcm: bytes) -> None:
        await self._ws.send(b"p" + pcm)            # 'p' + 生PCM

    async def end(self) -> None:
        await self._ws.send("e")
```

```python
def parse_event(raw: str) -> AsrEvent | None:
    code = raw[0]
    body = raw[2:] if len(raw) > 2 else ""
    if code == "U":                       # 途中結果 → ライブ字幕
        return AsrEvent(type="interim", text=_extract_text(body))
    if code == "A":                       # 確定結果
        data = _loads(body)
        err = str(data.get("code") or "") or str(data.get("message") or "")
        return AsrEvent(type="error", message=err) if err \
            else AsrEvent(type="final", text=str(data.get("text") or ""))
    return None                           # S/E/C/G・エコーは無視
```

ブラウザには AmiVoice の生プロトコルを見せず、`/ws/asr` で薄い自前 JSON を被せています（`start` / バイナリPCM / `stop` を送ると、`interim` / `final` / `error` が返る）。ブラウザ側は `getUserMedia` → `AudioWorklet` で 16kHz PCM にダウンサンプリングして送るだけです。

### ハマりどころ

- **音声フォーマット文字列**: ヘッダ付きファイル用の `16K` と、生ストリーム用の `LSB16K` を取り違えると無音認識になります。生ストリームは `LSB16K`。
- **ダウンサンプリング**: ブラウザのマイクは 48kHz が普通。AudioWorklet で 16kHz へ確実に間引かないと精度が落ちます。
- **切り分け**: 「録音 → AmiVoice → 確定テキストを print」する最小スクリプトを先に1本通すと、フロントとサーバのどちらが原因か切り分けやすいです。

### 1ターンの流れ

```mermaid
sequenceDiagram
    actor U as 求職者(ブラウザ)
    participant F as FastAPI
    participant G as Gemini
    participant AV as AmiVoice

    U->>F: POST /api/sessions (profile)
    F->>G: 質問生成(レイヤーLLM)
    G-->>F: theme / question
    F-->>U: 質問を表示

    U->>F: WS /ws/asr {start}
    F->>AV: s LSB16K -a-general authorization=APPKEY
    loop 録音中
        U->>F: PCM(binary)
        F->>AV: 'p' + pcm
        AV-->>F: U(途中結果)
        F-->>U: {interim} ライブ字幕
    end
    U->>F: {stop}
    F->>AV: e
    AV-->>F: A(確定結果)
    F-->>U: {final} 確定テキスト

    U->>F: POST /answer (transcript)
    F->>G: 評価+深掘り判定
    G-->>F: 評価 / 次の深掘り
    F-->>U: 評価 or 深掘り質問
    U->>F: POST /feedback
    F->>G: FB生成(stream)
    G-->>U: data:{text} 逐次
```

## レイヤー型 LLM 設計（独自性のコア）

「面接官の賢さ」を1個の巨大プロンプトに詰め込まず、**役割ごとのレイヤー**に分けました。

| Layer | 役割 |
|---|---|
| ThemePlanner | 次に掘るテーマを1つ生成 |
| QuestionSelector | テーマに沿った質問文を生成 |
| CombinedEvaluator | 評価＋深掘り要否/狙う層を**1コール**で |
| FeedbackGenerator | フィードバックを**ストリーミング**生成 |

### 評価を「考え方」と「伝え方」に分ける

面接FBで効くのは「で、何を直せばいい?」が分かること。そこで評価軸を**二層**に分けました。

- **思考フレーム**（中身の捉え方）: 質問意図の理解 / 経験の意味づけ / 論点の一貫性
- **表現フレーム**（伝え方）: 結論先出し（PREP/STAR）/ 定量根拠 / 簡潔さ

各軸が `thinking` / `expression` どちらに属するかを返すので、「**内容はいいが構成で損している**」のか「**そもそも質問の意図を取り違えている**」のかを切り分けられます。

### 深掘りは「層を下げる」ラダリング

深掘りは回数だけでなく**狙う層**を持たせ、事実→理由→動機へ段階的に降ります。

| 層 | 狙い |
|---|---|
| 表層 `SURFACE` | 事実・経緯（何を・いつ・どれだけ） |
| 中層 `REASON` | 理由・背景（なぜそうした） |
| 本質層 `CORE` | 動機・価値観（何を大事にしているか） |

ここが設計の肝で、**LLM に丸投げせず、ラダリングと最大深さは Python 側で決定的に担保**します。

```python
def apply_followup_policy(evaluation, *, current_depth, current_layer):
    if current_depth >= MAX_FOLLOWUP_DEPTH:   # 最大深さで打ち切り
        return _stop()
    deeper = _DEEPER_LAYER[current_layer]
    if deeper is None:                         # 本質層まで降りたら打ち切り
        return _stop()
    if not (evaluation.needs_followup or _gap_count(evaluation) >= 2):
        return _stop()
    evaluation.next_layer = deeper             # 次は必ず一段深い層
    return evaluation
```

**LLM の自由な判断（どこを深掘るか）と、決定的に守りたい制約（深さの上限・層の進み方）を分離すること**でLLM が「もっと深掘りたい」と言っても上限で止まるし、逆に弱点が2つ以上あれば「不要」と言われても継続します。

### ターン全体の状態機械

```mermaid
flowchart TD
    gen["質問生成"] --> show["質問表示"]
    show --> mic{"マイク可?"}
    mic -- "はい" --> rec["録音→ライブ字幕→確定<br/>(AmiVoice)"]
    mic -- "いいえ/失敗" --> manual["手入力<br/>(フォールバック)"]
    rec --> eval["二層評価"]
    manual --> eval
    eval --> dec{"深掘り必要?<br/>(上限・本質層まで)"}
    dec -- "はい" --> deeper["一段深い層で深掘り"]
    deeper --> show
    dec -- "いいえ" --> fb["FB生成(SSE)"]
    fb --> turns{"max_turns到達?"}
    turns -- "いいえ" --> gen
    turns -- "はい" --> summary["サマリ表示"]
```

## プロンプト設計でハマった「1問1論点」

最初、一次面接なのに LLM がこんな質問を生成しました。

> 現在の職場で感じている課題と、その課題に対してどう改善を働きかけたか具体的に。**また**、転職が必要だと判断した理由と、弊社で何を実現したいかも**あわせて**お聞かせください。

内容は的確ですが、**1問に論点を4つ詰め込んでいて**回答者が何から答えればいいか迷います。しかもこれは、本来**深掘りレイヤーが段階的に引き出すべき領域**を主質問が先取りしてしまっている状態でした。

対策として QuestionSelector のプロンプトに「**論点は1つに絞る／複数の問いを『また』『あわせて』で連結しない／残りは深掘りに委ねる**」という制約を明示。レイヤー設計を活かすには、各レイヤーの出力を欲張らせないことが大事だと学びました。

## AmiVoice × LLM が噛み合った2つの気づき

実際に何セッションも声で練習してみて、「音声認識」と「LLM」を組み合わせたからこそ効いた瞬間が2つありました。

### 1. 言い淀みを「あえて残す」と練習になる

最初は「えーと」「あのー」が文字起こしから消えていました。AmiVoice は既定でフィラー（不要語）を自動除去するためです。でも面接練習では、**言い淀みこそ直したい癖**です。そこで接続パラメータに `keepFillerToken=1` を付け、フィラーを残す設定にしました。

```
s LSB16K -a-general authorization=APPKEY keepFillerToken=1
```

残されたフィラーは結果テキスト中で半角 `%` に囲まれて届く（例: `%えーと%本日は`）ので、表示前に `%` だけ外して地の文に戻します。これで「自分が無意識に挟んでいる『えーと』の多さ」が字幕とフィードバックに可視化され、**簡潔さ（表現フレーム）の評価に直結**するようになりました。

### 2. 聞き取れなかった専門用語を、LLM が文脈で吸収してくれた

声で答えると、どうしても専門用語が認識で崩れます。実際にこんな崩れ方をしました。

| 話した用語 | AmiVoice の認識結果 |
|---|---|
| ストラングラー・パターン | ストロング**な**パターン |
| アンチコラプションレイヤー | アンチ**トラクション**レイヤー |

面白かったのは、**この崩れたテキストをそのまま評価レイヤーに渡しても、LLM が文脈から「言いたかった用語」を推測して、フィードバックで補正してくれた**ことです。

```
**専門用語の補足：**
- 「ストロングなパターン（おそらくストラングラー・パターンの言い間違い、または
  独自の呼称）」や「アンチトラクションレイヤー（正しくはアンチコラプションレイヤー /
  腐敗防止層）」など、専門用語が惜しい箇所がありました。1次面接では相手もエンジニアで
  あることが多いため、用語を正確に使うか、あるいは「既存を活かしつつ新機能を切り出す
  手法」のように平易な言葉で補足するとより安全です。
```

音声認識は「完璧な文字起こし」を必ずしも返しませんが、**後段の LLM が意味を補完する**ことで、認識誤りがそのまま評価の破綻にはつながりませんでした。むしろ「用語が惜しい」という、本来なら人間の面接官しか気づけないような指摘まで出てきます。**ASR の弱点を LLM が補い合う**この関係は、音声 × LLM を組むうえで素直に嬉しい発見でした。

## その他開発における工夫

外部依存（Gemini / AmiVoice）は**必ずモック**し、レイヤーごとに pytest を書きました。AmiVoice のイベントパースはピュア関数なので、実 WebSocket なしで網羅できます。さらに ASR と LLM をモックして「開始 → 質問 → 回答 → 評価 → 深掘り → FB → サマリ」を一気通貫で検証する結合テストも用意。`make lint`（ruff + mypy strict）と `make test` を通すのを各実装ステップの完了条件にしました。

開発順では **AmiVoice を後回しにして、先にテキスト入力で全体を一周**させたのが効きました。多段 LLM の価値はテキストで検証でき、音声は後から差し替えるだけ。おかげで「音声が来なければ手入力で続行」というフォールバックも自然に実装できました。

## 試してみる

```bash
git clone <repo-url> koetsumu && cd koetsumu
uv sync
cp .env.example .env       # GEMINI_API_KEY と AMIVOICE_APPKEY を設定
make dev                   # http://127.0.0.1:8000
```

Python 3.11+ と [uv](https://docs.astral.sh/uv/)、Gemini API キー（Google AI Studio）、AmiVoice appkey があれば動きます。

> 補足: このアプリは**自端末で動かす前提**で、認証もレート制限も入れていません。そのまま公開サーバに置くと第三者にエンドポイントを叩かれて課金が膨らむリスクがあるので、公開する場合は認証・レート制限・CORS を必ず足してください。「ローカル完結」という割り切り自体が、鍵と課金を守る一番簡単な防御になっています。

## まとめ

- **AmiVoice のライブ字幕**で「声に出して答える」面接練習が成立しました。日本語リアルタイム認識がそのまま体験の主役になります。
- 独自の工夫は、**自端末で完結する簡易な構成**と、**LLM の自由度を Python 側の決定的ガードレールで縛るレイヤー設計**。
- **完全ローカル / OSS** で、クローンしてキー2本ですぐ試せます。

声で練習できる面接 AI、自分でも本番前に使うつもりで作りました。よければ動かしてみてください。

<!--
- <repo-url> を実際のリポジトリURLに置換
- デモGIF（録音→ライブ字幕→評価→FB）を「解きたかった課題」付近に差し込む
- published: true
-->
