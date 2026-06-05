"""AmiVoice リアルタイム音声認識 WebSocket クライアント（設計書 §9）。

公式仕様（docs.amivoice.com）に基づく中継用クライアント:
- 開始コマンド  `s <audio_format> <grammar_file_names> authorization=<APPKEY>`
- 音声データ    バイナリ `b'p' + pcm`
- 終了コマンド  `e`
- イベント      先頭1文字で種別。`U`=途中結果 / `A`=確定結果 / その他は無視。

APIキー（appkey）はサーバ側のみで保持し、ブラウザへ露出させない。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from types import TracebackType
from typing import Protocol

import websockets

# 既定のエンドポイント・音声フォーマット・接続エンジン（設計書 §9）。
DEFAULT_ENDPOINT = "wss://acp-api.amivoice.com/v1/nolog/"
DEFAULT_AUDIO_FORMAT = "LSB16K"  # 16kHz / 16bit / mono リトルエンディアン 生PCM
DEFAULT_ENGINE = "-a-general"  # 汎用日本語

# 既定の接続パラメータ（設計書 §9）。
# keepFillerToken=1 でフィラー（「えーと」「あのー」等）を除去せず残す。面接練習では
# 言い淀みも評価対象（伝え方の簡潔さ）にしたいので既定で有効化する。
# 残されたフィラーは半角 `%` で囲まれて届くため、表示前に `%` を除去して地の文に戻す。
DEFAULT_CONNECT_PARAMS = "keepFillerToken=1"


@dataclass(frozen=True)
class AsrEvent:
    """ブラウザへ中継する認識イベント（自前プロトコル、設計書 §9）。"""

    type: str  # "interim" | "final" | "error"
    text: str = ""
    message: str = ""


class AmiVoiceError(RuntimeError):
    """AmiVoice からのエラー応答。"""


def parse_event(raw: str) -> AsrEvent | None:
    """AmiVoice のイベント文字列を AsrEvent へ変換する。

    途中結果（`U`）/ 確定結果（`A`）/ エラーのみを返し、それ以外（S/E/C/G や
    コマンドエコー）は None を返して無視する。
    """
    if not raw:
        return None
    code = raw[0]
    body = raw[2:] if len(raw) > 2 else ""
    if code == "U":
        return AsrEvent(type="interim", text=_extract_text(body))
    if code == "A":
        data = _loads(body)
        err = str(data.get("code") or "") or str(data.get("message") or "")
        if err:
            return AsrEvent(type="error", message=err)
        return AsrEvent(type="final", text=_strip_filler_markers(str(data.get("text") or "")))
    return None


def _strip_filler_markers(text: str) -> str:
    """keepFillerToken=1 でフィラーを囲む半角 `%` を除去し、地の文に戻す。

    例: `%えーと%本日は` → `えーと本日は`。フィラー語そのものは残すので、
    言い淀みは文字起こしに反映されつつ、マーカ記号だけが消える。
    """
    return text.replace("%", "")


def _loads(body: str) -> dict[str, object]:
    try:
        parsed = json.loads(body) if body else {}
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _extract_text(body: str) -> str:
    return _strip_filler_markers(str(_loads(body).get("text") or ""))


class AsrClient(Protocol):
    """中継ハンドラ（api/ws.py）が依存する ASR クライアント・インターフェース。"""

    async def connect(self) -> None: ...

    async def start(self) -> None: ...

    async def send_audio(self, pcm: bytes) -> None: ...

    async def end(self) -> None: ...

    async def close(self) -> None: ...

    def events(self) -> AsyncIterator[AsrEvent]: ...


class AmiVoiceClient:
    """AmiVoice リアルタイム WS への接続・コマンド送信・イベント受信。"""

    def __init__(
        self,
        *,
        appkey: str,
        endpoint: str = DEFAULT_ENDPOINT,
        engine: str = DEFAULT_ENGINE,
        audio_format: str = DEFAULT_AUDIO_FORMAT,
        extra_params: str = DEFAULT_CONNECT_PARAMS,
    ) -> None:
        self._appkey = appkey
        self._endpoint = endpoint
        self._engine = engine
        self._audio_format = audio_format
        self._extra_params = extra_params
        self._ws: websockets.ClientConnection | None = None

    async def connect(self) -> None:
        self._ws = await websockets.connect(self._endpoint)

    async def __aenter__(self) -> AmiVoiceClient:
        await self.connect()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def start(self) -> None:
        """開始コマンドを送り、`s` 応答（成功/失敗）を確認する。"""
        cmd = f"s {self._audio_format} {self._engine} authorization={self._appkey}"
        if self._extra_params:
            cmd = f"{cmd} {self._extra_params}"
        await self._require_ws().send(cmd)
        resp = await self._require_ws().recv()
        text = resp.decode() if isinstance(resp, bytes | bytearray) else str(resp)
        # 応答は "s"（成功）または "s <error>"（失敗）。
        if text[:1] == "s" and text[1:].strip():
            raise AmiVoiceError(text[1:].strip())

    async def send_audio(self, pcm: bytes) -> None:
        """音声データを `b'p' + pcm` として送信する。"""
        await self._require_ws().send(b"p" + pcm)

    async def end(self) -> None:
        """終了コマンド `e` を送信する。"""
        await self._require_ws().send("e")

    async def close(self) -> None:
        if self._ws is not None:
            await self._ws.close()
            self._ws = None

    async def events(self) -> AsyncIterator[AsrEvent]:
        """AmiVoice からの途中/確定結果を AsrEvent として逐次 yield する。"""
        async for raw in self._require_ws():
            text = raw.decode() if isinstance(raw, bytes | bytearray) else str(raw)
            event = parse_event(text)
            if event is not None:
                yield event

    def _require_ws(self) -> websockets.ClientConnection:
        if self._ws is None:
            raise AmiVoiceError("not connected")
        return self._ws
