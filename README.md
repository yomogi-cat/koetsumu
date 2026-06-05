# 面接練習AI ローカル版（AmiVoice × レイヤーLLM）

AmiVoice リアルタイム音声認識と多段（レイヤー）LLM で動く、完全ローカルの面接練習アプリ。
クローンして APIキー2本（Gemini / AmiVoice）を設定すればそのまま動きます。
詳細設計は [`docs/design.md`](docs/design.md) が真実の源です。

## 前提

- Python 3.11+
- [uv](https://docs.astral.sh/uv/)
- Gemini API キー（Google AI Studio で発行）
- AmiVoice appkey（AmiVoice 開発者コンソールで発行）

## セットアップ（クローンから起動まで）

```bash
git clone <repo-url> interview-trainer
cd interview-trainer
uv sync                       # 依存をインストール（仮想環境を自動作成）
cp .env.example .env
# .env を編集し GEMINI_API_KEY と AMIVOICE_APPKEY を設定
make dev                      # http://127.0.0.1:8000 を開く
```

APIキー（`GEMINI_API_KEY` / `AMIVOICE_APPKEY`）が未設定だと、起動時に明確なメッセージで
停止します（fail-fast）。キーはサーバ側 `.env` のみで保持し、ブラウザには露出しません。

## 開発コマンド

```bash
make dev      # uvicorn --reload で起動（http://127.0.0.1:8000）
make test     # pytest
make lint     # ruff check + mypy
make format   # ruff format
```

## ブラウザでの使い方

`make dev` で起動し <http://127.0.0.1:8000> を開く。

1. 開始フォームに現職・面接ステージ等を入力 → 「面接を開始」。
2. 質問が表示されたら「録音開始」→ 話す（ライブ字幕が出る）→「■ 停止」。
3. 「回答テキスト」に認識結果が入る（編集・手入力も可）→「回答を提出」。
4. 評価が表示され、深掘り質問が出たら同じ要領で再回答。深掘りが終わるとフィードバックが
   ストリーミング表示される。
5. ターンを繰り返し、`max_turns` 到達でサマリ画面（全ターンの履歴）になる。

> マイク権限を拒否した／音声認識サーバ（AmiVoice）に繋がらない場合は、エラーが表示され
> **「回答テキスト」への手入力にフォールバック**して続行できます（設計書 §13）。

## 手動確認チェックリスト（フロント、設計書 §14）

実 `GEMINI_API_KEY` / `AMIVOICE_APPKEY` を `.env` に設定し、`make dev` 起動後にブラウザで:

- [ ] 開始フォーム送信で最初の質問が表示される（REST `/api/sessions`）。
- [ ] 「録音開始」でマイク権限が要求され、話すとライブ字幕（途中結果）が出る（WS `/ws/asr`）。
- [ ] 「停止」で確定テキストが「回答テキスト」に入る。
- [ ] 「回答を提出」で評価が表示され、必要に応じ深掘り質問が出る（REST `/answer`）。
- [ ] 深掘り終了後にフィードバックが逐次表示される（SSE `/feedback`）。
- [ ] 最終ターン後にサマリ（全ターン履歴）が表示される。
- [ ] マイクを拒否しても、手入力でひととおり完走できる（フォールバック）。
- [ ] 開始画面の「過去のセッション」から完了済みセッションを閲覧できる。

## エラー処理 / フォールバック（設計書 §13）

- **APIキー未設定**: 起動時に明確なメッセージで停止（fail-fast）。
- **AmiVoice 接続不可 / マイク権限拒否**: エラー表示のうえ、「回答テキスト」への手入力で続行可能。
- **Gemini エラー / レート制限**: サーバ側で指数バックオフにより数回リトライ。最終的に失敗した
  場合は平易なメッセージ（REST は 502、フィードバックは SSE の `error` イベント）を返す。
- **サーバ再起動**: 確定済みターンは SQLite に保存され、`GET /api/sessions/{id}` で閲覧可能。

## トラブルシューティング

- `[config] 必須の環境変数が未設定です` → `.env` に `GEMINI_API_KEY` / `AMIVOICE_APPKEY` を設定。
- ブラウザでマイクが使えない → `http://127.0.0.1:8000`（localhost）で開く。HTTPS でない別ホスト
  では `getUserMedia` がブロックされることがある。使えない場合も手入力で続行できる。
- `make` が無い環境 → `uv run uvicorn interview_trainer.main:app --reload` で直接起動可能。

## 実装状況

設計書 §17 のフェーズ進捗チェックリストが進捗の単一の源です。**フェーズ1〜7 まで実装済み**
（テキスト/音声どちらでも 1 セッション完走可能、履歴閲覧・エラー処理・フォールバック込み）。
