"""テスト共通フィクスチャ。"""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def required_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """必須環境変数をダミー値で設定する（`main` の import 等に必要）。

    DB は一時ファイルに向け、リポジトリへ書き込まないようにする。
    """
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gemini-key")
    monkeypatch.setenv("AMIVOICE_APPKEY", "dummy-amivoice-appkey")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
