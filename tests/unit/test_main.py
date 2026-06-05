"""FastAPI 骨組みと静的配信の確認（フェーズ1の検証ゴール）。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(required_env: None) -> TestClient:
    """必須環境変数を設定したうえで `app` を import してクライアント化する。"""
    from interview_trainer.main import app

    return TestClient(app)


def test_healthz(client: TestClient) -> None:
    """ヘルスチェックが ok を返す。"""
    res = client.get("/healthz")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_index_page_served(client: TestClient) -> None:
    """ルートで index.html が配信される（= make dev でページが開く）。"""
    res = client.get("/")
    assert res.status_code == 200
    assert "面接練習AI ローカル版" in res.text
    # フェーズ6: 開始フォーム・録音・字幕の UI 要素が含まれる。
    assert 'id="start-form"' in res.text
    assert 'id="btn-record"' in res.text
    assert 'id="caption-live"' in res.text
    # フェーズ7: 履歴閲覧の UI 要素が含まれる。
    assert 'id="history-list"' in res.text


def test_frontend_assets_served(client: TestClient) -> None:
    """フロント資産（app.js / audio-worklet.js / styles.css）が配信される。"""
    for path, needle in [
        ("/app.js", "/ws/asr"),  # WS 中継へ接続する配線
        ("/audio-worklet.js", "registerProcessor"),  # ダウンサンプラ登録
        ("/styles.css", "container"),
    ]:
        res = client.get(path)
        assert res.status_code == 200, path
        assert needle in res.text, path
