"""`/ws/asr` 中継の検証（AmiVoice を偽クライアントへ差し替え、設計書 §9 / §14）。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from interview_trainer.asr.amivoice import AsrEvent


class FakeAsrClient:
    """AmiVoice の代わりに固定の途中/確定結果を返す偽クライアント。"""

    def __init__(self) -> None:
        self.audio: list[bytes] = []
        self.started = False
        self.ended = False
        self.closed = False
        self._queue: asyncio.Queue[AsrEvent | None] = asyncio.Queue()

    async def connect(self) -> None:
        pass

    async def start(self) -> None:
        self.started = True

    async def send_audio(self, pcm: bytes) -> None:
        self.audio.append(pcm)

    async def end(self) -> None:
        self.ended = True
        await self._queue.put(AsrEvent(type="interim", text="こんにち..."))
        await self._queue.put(AsrEvent(type="final", text="こんにちは"))
        await self._queue.put(None)

    async def close(self) -> None:
        self.closed = True

    async def events(self) -> AsyncIterator[AsrEvent]:
        while True:
            event = await self._queue.get()
            if event is None:
                return
            yield event


@pytest.fixture
def client_and_fake(
    required_env: None, tmp_path: Path
) -> Iterator[tuple[TestClient, FakeAsrClient]]:
    from interview_trainer.main import app

    fake = FakeAsrClient()
    app.state.asr_client_factory = lambda: fake
    yield TestClient(app), fake


def test_ws_asr_relays_audio_and_captions(
    client_and_fake: tuple[TestClient, FakeAsrClient],
) -> None:
    client, fake = client_and_fake

    with client.websocket_connect("/ws/asr") as ws:
        ws.send_json({"type": "start"})
        ws.send_bytes(b"\x01\x02")
        ws.send_json({"type": "stop"})
        first = ws.receive_json()
        second = ws.receive_json()

    assert first == {"type": "interim", "text": "こんにち..."}
    assert second == {"type": "final", "text": "こんにちは"}
    assert fake.audio == [b"\x01\x02"]
    assert fake.started is True
    assert fake.ended is True
