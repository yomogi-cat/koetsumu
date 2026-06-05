"""FastAPI アプリ本体（ルート登録・静的配信）。

フェーズ5までで、ヘルスチェック・セッション/ターンの REST/SSE・`/ws/asr`（AmiVoice
中継）・静的配信を提供する。フロント配線はフェーズ6。
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from interview_trainer.agent.orchestrator import Orchestrator
from interview_trainer.api import sessions, ws
from interview_trainer.asr.amivoice import (
    DEFAULT_ENDPOINT,
    DEFAULT_ENGINE,
    AmiVoiceClient,
    AsrClient,
)
from interview_trainer.config import load_settings
from interview_trainer.llm import build_llm
from interview_trainer.store import SessionStore

# 起動時に必須キーを検証（欠落なら fail-fast で即終了）。
settings = load_settings()

# リポジトリ直下の static/ を配信対象にする。
STATIC_DIR = Path(__file__).resolve().parents[2] / "static"

app = FastAPI(title="面接練習AI ローカル版")

# レイヤーAI のオーケストレータを起動時に組み立て、リクエストから参照する。
app.state.orchestrator = Orchestrator(
    llm=build_llm(settings),
    store=SessionStore(settings.db_path),
    max_turns=settings.max_turns,
)


def _build_asr_client() -> AsrClient:
    """AmiVoice クライアントを生成する（appkey はサーバ側のみ）。"""
    return AmiVoiceClient(
        appkey=settings.amivoice_appkey,
        endpoint=settings.amivoice_ws_endpoint or DEFAULT_ENDPOINT,
        engine=settings.amivoice_engine or DEFAULT_ENGINE,
    )


app.state.asr_client_factory = _build_asr_client


@app.get("/healthz")
def healthz() -> dict[str, str]:
    """死活確認エンドポイント。"""
    return {"status": "ok"}


# API / WS ルートを先に登録（"/" の静的マウントは貪欲に全パスを受けるため）。
app.include_router(sessions.router)
app.include_router(ws.router)

# StaticFiles を "/" にマウント。html=True で index.html を配信。
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
