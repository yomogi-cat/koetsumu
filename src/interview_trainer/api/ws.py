"""`/ws/asr` WebSocket 中継ハンドラ（設計書 §9 / §10）。

ブラウザ ⇄ サーバ ⇄ AmiVoice を中継する。自前プロトコル:

    ブラウザ → サーバ: {"type":"start"} / <binary PCM> / {"type":"stop"}
    サーバ → ブラウザ: {"type":"interim"|"final","text":...} / {"type":"error","message":...}

AmiVoice 接続はファクトリ（`app.state.asr_client_factory`）経由で生成し、テストでは
偽クライアントへ差し替える（APIキーをブラウザに露出させない）。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import cast

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from interview_trainer.asr.amivoice import AmiVoiceError, AsrClient

router = APIRouter()

AsrClientFactory = Callable[[], AsrClient]


def _factory(websocket: WebSocket) -> AsrClientFactory:
    factory = getattr(websocket.app.state, "asr_client_factory", None)
    if factory is None:  # pragma: no cover - 実行時の保険
        raise RuntimeError("asr_client_factory is not configured")
    return cast(AsrClientFactory, factory)


async def _pump_events(client: AsrClient, websocket: WebSocket) -> None:
    """AmiVoice の途中/確定結果をブラウザへ転送する。"""
    try:
        async for event in client.events():
            payload: dict[str, str] = {"type": event.type}
            if event.type == "error":
                payload["message"] = event.message
            else:
                payload["text"] = event.text
            await websocket.send_json(payload)
    except WebSocketDisconnect:  # pragma: no cover - 切断時は黙って終了
        pass


@router.websocket("/ws/asr")
async def asr_relay(websocket: WebSocket) -> None:
    """ブラウザの音声を AmiVoice へ中継し、字幕を返す。"""
    await websocket.accept()
    factory = _factory(websocket)
    client: AsrClient | None = None
    events_task: asyncio.Task[None] | None = None
    started = False
    ended = False

    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break

            data_bytes = message.get("bytes")
            data_text = message.get("text")

            if data_text is not None:
                control = json.loads(data_text)
                kind = control.get("type")
                if kind == "start" and not started:
                    client = factory()
                    await client.connect()
                    try:
                        await client.start()
                    except AmiVoiceError as exc:
                        await websocket.send_json({"type": "error", "message": str(exc)})
                        break
                    started = True
                    events_task = asyncio.create_task(_pump_events(client, websocket))
                elif kind == "stop":
                    if client is not None:
                        await client.end()
                        ended = True
                    break
            elif data_bytes is not None and client is not None:
                await client.send_audio(data_bytes)
    except WebSocketDisconnect:
        pass
    finally:
        if client is not None and started and not ended:
            try:
                await client.end()
            except Exception:  # pragma: no cover - 終了処理は握りつぶす
                pass
        if events_task is not None:
            try:
                await events_task
            except Exception:  # pragma: no cover
                pass
        if client is not None:
            await client.close()
        try:
            await websocket.close()
        except Exception:  # pragma: no cover - 既に閉じている場合
            pass
