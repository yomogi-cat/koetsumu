"""Gemini ラッパー（`llm.py`）の契約検証（SDK を注入モック）。"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel

from interview_trainer.llm import GeminiClient, LLMError


class _Sample(BaseModel):
    value: str


class _FakeResponse:
    def __init__(self, parsed: object, text: str) -> None:
        self.parsed = parsed
        self.text = text


class _FakeModels:
    def __init__(self, response: _FakeResponse) -> None:
        self._response = response
        self.last_kwargs: dict[str, Any] = {}
        self.streamed: list[Any] = []

    def generate_content(self, **kwargs: Any) -> _FakeResponse:
        self.last_kwargs = kwargs
        return self._response

    def generate_content_stream(self, **kwargs: Any) -> list[Any]:
        self.last_kwargs = kwargs
        return self.streamed


class _FakeClient:
    def __init__(self, response: _FakeResponse) -> None:
        self.models = _FakeModels(response)


def test_generate_structured_returns_parsed() -> None:
    parsed = _Sample(value="ok")
    client = _FakeClient(_FakeResponse(parsed=parsed, text='{"value": "ignored"}'))
    gemini = GeminiClient(api_key="k", model="m", client=client)

    result = gemini.generate_structured(system="sys", prompt="p", schema=_Sample)

    assert result is parsed
    # model / contents / config が SDK に渡る。
    kwargs = client.models.last_kwargs
    assert kwargs["model"] == "m"
    assert kwargs["contents"] == "p"
    assert kwargs["config"].system_instruction == "sys"
    assert kwargs["config"].response_mime_type == "application/json"


def test_generate_structured_falls_back_to_json() -> None:
    """SDK が parsed を返さない場合は JSON 本文から復元する。"""
    client = _FakeClient(_FakeResponse(parsed=None, text='{"value": "from-json"}'))
    gemini = GeminiClient(api_key="k", model="m", client=client)

    result = gemini.generate_structured(system="s", prompt="p", schema=_Sample)

    assert result == _Sample(value="from-json")


def test_stream_text_yields_nonempty_chunks() -> None:
    client = _FakeClient(_FakeResponse(parsed=None, text=""))

    class _Chunk:
        def __init__(self, text: str | None) -> None:
            self.text = text

    client.models.streamed = [_Chunk("あ"), _Chunk(None), _Chunk("い")]
    gemini = GeminiClient(api_key="k", model="m", client=client)

    chunks = list(gemini.stream_text(system="s", prompt="p"))

    assert chunks == ["あ", "い"]


# --- リトライ / バックオフ（設計書 §13） ---


class _FlakyModels:
    """最初の `fail_times` 回は例外、その後は成功する generate_content。"""

    def __init__(self, *, fail_times: int, response: _FakeResponse) -> None:
        self._fail_times = fail_times
        self._response = response
        self.calls = 0

    def generate_content(self, **kwargs: Any) -> _FakeResponse:
        self.calls += 1
        if self.calls <= self._fail_times:
            raise RuntimeError("rate limit")
        return self._response


class _FlakyClient:
    def __init__(self, models: _FlakyModels) -> None:
        self.models = models


def test_generate_structured_retries_then_succeeds() -> None:
    delays: list[float] = []
    models = _FlakyModels(fail_times=2, response=_FakeResponse(_Sample(value="ok"), "{}"))
    gemini = GeminiClient(
        api_key="k",
        model="m",
        client=_FlakyClient(models),
        max_retries=3,
        backoff_base=0.5,
        sleep=delays.append,
    )

    result = gemini.generate_structured(system="s", prompt="p", schema=_Sample)

    assert result == _Sample(value="ok")
    assert models.calls == 3  # 2 回失敗 + 1 回成功
    assert delays == [0.5, 1.0]  # 指数バックオフ（base * 2**attempt）


def test_generate_structured_raises_llm_error_after_max_retries() -> None:
    models = _FlakyModels(fail_times=99, response=_FakeResponse(_Sample(value="x"), "{}"))
    gemini = GeminiClient(
        api_key="k",
        model="m",
        client=_FlakyClient(models),
        max_retries=2,
        backoff_base=0.0,
        sleep=lambda _d: None,
    )

    with pytest.raises(LLMError):
        gemini.generate_structured(system="s", prompt="p", schema=_Sample)

    assert models.calls == 3  # 初回 + リトライ 2 回


class _ApiError(Exception):
    """google-genai の APIError を模す（HTTP ステータスを code に持つ）。"""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


class _ErroringModels:
    """毎回 `exc` を送出する generate_content（呼び出し回数を記録）。"""

    def __init__(self, exc: Exception) -> None:
        self._exc = exc
        self.calls = 0

    def generate_content(self, **kwargs: Any) -> _FakeResponse:
        self.calls += 1
        raise self._exc


class _ErroringClient:
    def __init__(self, models: _ErroringModels) -> None:
        self.models = models


@pytest.mark.parametrize("code", [400, 401, 403, 404, 429])
def test_non_retryable_4xx_fails_immediately(code: int) -> None:
    """4xx（クレジット切れ・認証・モデル名不正等）はリトライせず即諦める。"""
    delays: list[float] = []
    models = _ErroringModels(_ApiError(code, "non-retryable"))
    gemini = GeminiClient(
        api_key="k",
        model="m",
        client=_ErroringClient(models),
        max_retries=3,
        backoff_base=0.5,
        sleep=delays.append,
    )

    with pytest.raises(LLMError):
        gemini.generate_structured(system="s", prompt="p", schema=_Sample)

    assert models.calls == 1  # 1 回で諦める
    assert delays == []  # 待機もしない


def test_retryable_5xx_retries() -> None:
    """5xx は一時的とみなし、従来どおりリトライする。"""
    models = _ErroringModels(_ApiError(503, "service unavailable"))
    gemini = GeminiClient(
        api_key="k",
        model="m",
        client=_ErroringClient(models),
        max_retries=2,
        backoff_base=0.0,
        sleep=lambda _d: None,
    )

    with pytest.raises(LLMError):
        gemini.generate_structured(system="s", prompt="p", schema=_Sample)

    assert models.calls == 3  # 初回 + リトライ 2 回
