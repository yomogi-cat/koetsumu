"""`config.py` の fail-fast 検証（設計書 §11 / §14）。"""

from __future__ import annotations

import pytest

from interview_trainer.config import Settings, load_settings


def test_missing_required_keys_exits(monkeypatch: pytest.MonkeyPatch) -> None:
    """必須キー欠落時は SystemExit(1) で即終了する。"""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("AMIVOICE_APPKEY", raising=False)

    with pytest.raises(SystemExit) as exc_info:
        # `.env` を読ませない（環境変数のみで判定する）。
        load_settings(_env_file=None)

    assert exc_info.value.code == 1


def test_loads_with_required_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """必須キーが揃えば設定が読み込め、任意キーは既定値になる。"""
    monkeypatch.setenv("GEMINI_API_KEY", "k-gemini")
    monkeypatch.setenv("AMIVOICE_APPKEY", "k-amivoice")

    settings = load_settings(_env_file=None)

    assert isinstance(settings, Settings)
    assert settings.gemini_api_key == "k-gemini"
    assert settings.amivoice_appkey == "k-amivoice"
    # 任意キーの既定値（設計書 §11）。
    assert settings.gemini_model == "gemini-2.5-flash"
    assert settings.max_turns == 5
    # 未設定の AmiVoice 系は空（main.py で公式既定にフォールバックする）。
    assert settings.amivoice_ws_endpoint == ""
    assert settings.amivoice_engine == ""
    assert settings.save_recordings is False
    assert settings.host == "127.0.0.1"
    assert settings.port == 8000


def test_optional_keys_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """任意キーは環境変数で上書きできる（型変換含む）。"""
    monkeypatch.setenv("GEMINI_API_KEY", "k-gemini")
    monkeypatch.setenv("AMIVOICE_APPKEY", "k-amivoice")
    monkeypatch.setenv("MAX_TURNS", "3")
    monkeypatch.setenv("SAVE_RECORDINGS", "true")

    settings = load_settings(_env_file=None)

    assert settings.max_turns == 3
    assert settings.save_recordings is True


def test_inline_comment_in_amivoice_keys_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    """`.env` 空値行のインラインコメント混入は空扱いにして既定へフォールバックさせる。"""
    monkeypatch.setenv("GEMINI_API_KEY", "k-gemini")
    monkeypatch.setenv("AMIVOICE_APPKEY", "k-amivoice")
    # dotenv パーサが空値行で拾ってしまうコメント文字列を模す。
    monkeypatch.setenv("AMIVOICE_WS_ENDPOINT", "# 既定は公式の本番エンドポイント（要確認）")
    monkeypatch.setenv("AMIVOICE_ENGINE", "  # 接続エンジン")

    settings = load_settings(_env_file=None)

    assert settings.amivoice_ws_endpoint == ""
    assert settings.amivoice_engine == ""
