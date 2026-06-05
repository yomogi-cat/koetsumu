"""Gemini ラッパー（構造化出力 / ストリーミング）。

`google-genai` SDK（APIキー認証）を薄く包む。レイヤーは具象クラスではなく
`LLM` プロトコルに依存し、テストでは外部依存をモックする（設計書 §2 / §14）。

Gemini のエラー/レート制限には**指数バックオフで数回リトライ**し、最終的に失敗したら
`LLMError` を送出する（上位 API が平易なメッセージに変換する。設計書 §13）。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Protocol, TypeVar

from pydantic import BaseModel

if TYPE_CHECKING:
    from interview_trainer.config import Settings

T = TypeVar("T", bound=BaseModel)
R = TypeVar("R")

# リトライの既定（設計書 §13）。
DEFAULT_MAX_RETRIES = 3
DEFAULT_BACKOFF_BASE = 0.5  # 秒（指数バックオフの基準。待機は base * 2**attempt）


class LLMError(RuntimeError):
    """リトライしても Gemini 呼び出しが成功しなかったときに送出する。"""


def _is_non_retryable(exc: Exception) -> bool:
    """再試行しても直らない失敗（即諦めるべき）かを判定する。

    google-genai の `APIError` は HTTP ステータスを `code` / `status_code` で持つ。
    4xx（400 不正リクエスト / 401・403 認証・権限 / 404 モデル名不正 /
    429 クレジット切れ・レート上限）は再試行しても直らないため即諦める。
    5xx・ネットワーク瞬断・ステータス不明の例外は一時的とみなしてリトライする。
    """
    code = getattr(exc, "code", None)
    if not isinstance(code, int):
        code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return 400 <= code < 500
    return False


class LLM(Protocol):
    """レイヤーが依存する LLM インターフェース。"""

    def generate_structured(self, *, system: str, prompt: str, schema: type[T]) -> T:
        """`schema` に従う構造化出力を1コールで生成して返す。"""
        ...

    def stream_text(self, *, system: str, prompt: str) -> Iterator[str]:
        """テキストをストリーミングで逐次生成する（フィードバック用）。"""
        ...


class GeminiClient:
    """`google-genai` を用いた `LLM` 実装。

    `client` を注入できるようにしてあり、テストでは SDK を呼ばない偽クライアントを
    渡せる（本番では `None` のまま `genai.Client` を構築する）。リトライの `sleep` も
    差し替え可能にして、テストでは待機しない。
    """

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        client: object | None = None,
        max_retries: int = DEFAULT_MAX_RETRIES,
        backoff_base: float = DEFAULT_BACKOFF_BASE,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if client is None:
            from google import genai

            client = genai.Client(api_key=api_key)
        self._client = client
        self._model = model
        self._max_retries = max_retries
        self._backoff_base = backoff_base
        self._sleep = sleep

    def _with_retry(self, what: str, call: Callable[[], R]) -> R:
        """`call` を指数バックオフでリトライする。全試行失敗で `LLMError`。

        非一時的な失敗（4xx: 認証・権限・モデル名不正・クレジット切れ等）は
        リトライしても直らないため、待たずに即 `LLMError` を送出する。
        """
        last_exc: Exception | None = None
        attempts = 0
        for attempt in range(self._max_retries + 1):
            attempts = attempt + 1
            try:
                return call()
            except Exception as exc:  # noqa: BLE001 - 全例外を捕捉して分類する
                last_exc = exc
                if _is_non_retryable(exc):
                    break  # 即諦める（リトライしない）
                if attempt >= self._max_retries:
                    break
                self._sleep(self._backoff_base * (2**attempt))
        raise LLMError(
            f"Gemini 呼び出しに失敗しました（{what}、{attempts} 回試行）: {last_exc}"
        ) from last_exc

    def generate_structured(self, *, system: str, prompt: str, schema: type[T]) -> T:
        def call() -> T:
            from google.genai import types

            config = types.GenerateContentConfig(
                system_instruction=system,
                response_mime_type="application/json",
                response_schema=schema,
            )
            response = self._client.models.generate_content(  # type: ignore[attr-defined]
                model=self._model,
                contents=prompt,
                config=config,
            )
            parsed = response.parsed
            if isinstance(parsed, schema):
                return parsed
            # SDK が parsed を返さない場合は JSON 本文から復元する。
            return schema.model_validate_json(response.text)

        return self._with_retry("generate_structured", call)

    def stream_text(self, *, system: str, prompt: str) -> Iterator[str]:
        def open_stream() -> Iterator[object]:
            from google.genai import types

            config = types.GenerateContentConfig(system_instruction=system)
            return iter(
                self._client.models.generate_content_stream(  # type: ignore[attr-defined]
                    model=self._model,
                    contents=prompt,
                    config=config,
                )
            )

        # ストリーム開始（接続確立）までをリトライ対象にする。
        stream = self._with_retry("stream_text", open_stream)
        for chunk in stream:
            text = getattr(chunk, "text", None)
            if text:
                yield text


def build_llm(settings: Settings) -> GeminiClient:
    """設定から `GeminiClient` を構築する。"""
    return GeminiClient(api_key=settings.gemini_api_key, model=settings.gemini_model)
