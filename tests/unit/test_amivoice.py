"""AmiVoice WS クライアントの検証（ダミー WS サーバ、設計書 §14）。"""

from __future__ import annotations

import asyncio
from typing import Any

import websockets

from interview_trainer.asr.amivoice import AmiVoiceClient, AsrEvent, parse_event

# --- parse_event（純関数） ---


def test_parse_interim() -> None:
    assert parse_event('U {"text":"こんにち..."}') == AsrEvent(type="interim", text="こんにち...")


def test_parse_final() -> None:
    assert parse_event('A {"text":"こんにちは","code":"","message":""}') == AsrEvent(
        type="final", text="こんにちは"
    )


def test_parse_strips_filler_markers() -> None:
    # keepFillerToken=1 のフィラーは半角 % で囲まれて届く。% は外し、語は残す。
    assert parse_event('A {"text":"%えーと%本日は","code":"","message":""}') == AsrEvent(
        type="final", text="えーと本日は"
    )
    assert parse_event('U {"text":"%あの%"}') == AsrEvent(type="interim", text="あの")


def test_parse_final_error() -> None:
    ev = parse_event('A {"text":"","code":"","message":"recognition failed"}')
    assert ev == AsrEvent(type="error", message="recognition failed")


def test_parse_ignores_other_packets() -> None:
    assert parse_event("S 0") is None  # 発話区間開始
    assert parse_event("C") is None  # 認識開始
    assert parse_event("s") is None  # コマンドエコー
    assert parse_event("") is None


# --- AmiVoiceClient（ダミー WS サーバとの往復） ---


async def _serve_and_exchange() -> tuple[dict[str, Any], list[AsrEvent]]:
    received: dict[str, Any] = {"start": None, "audio": [], "ended": False}

    async def handler(connection: Any) -> None:
        received["start"] = await connection.recv()
        await connection.send("s")  # 開始成功のエコー
        async for msg in connection:
            if isinstance(msg, bytes | bytearray):
                received["audio"].append(bytes(msg))
            elif msg == "e":
                received["ended"] = True
                await connection.send('U {"text":"こんにち..."}')
                await connection.send('A {"text":"こんにちは","code":"","message":""}')
                await connection.send("e")
                break

    async with websockets.serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        client = AmiVoiceClient(appkey="KEY", endpoint=f"ws://127.0.0.1:{port}")
        async with client:
            await client.start()
            await client.send_audio(b"\x01\x02\x03\x04")
            await client.end()
            events = [ev async for ev in client.events()]
    return received, events


def test_client_sends_commands_and_parses_results() -> None:
    received, events = asyncio.run(_serve_and_exchange())

    # 開始コマンド書式（LSB16K / -a-general / authorization / keepFillerToken）。
    assert received["start"] == "s LSB16K -a-general authorization=KEY keepFillerToken=1"
    # 音声は b'p' + pcm で転送される。
    assert received["audio"] == [b"p\x01\x02\x03\x04"]
    assert received["ended"] is True
    # 途中→確定の順でパースされる。
    assert [e.type for e in events] == ["interim", "final"]
    assert events[1].text == "こんにちは"
