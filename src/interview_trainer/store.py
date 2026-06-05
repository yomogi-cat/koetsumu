"""SQLite による履歴永続化（設計書 §3 / §11）。

`Session` を JSON 1 列に保存する薄いストア層。各ターン確定時に upsert され、
サーバ再起動後も `GET /api/sessions/{id}` から復元・閲覧できる（設計書 §6）。
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from interview_trainer.schemas import Session

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id          TEXT PRIMARY KEY,
    created_at  TEXT NOT NULL,
    status      TEXT NOT NULL,
    data        TEXT NOT NULL
)
"""


class SessionStore:
    """`Session` の保存・取得・一覧を提供する。"""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        if db_path != ":memory:":
            Path(db_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn, conn:
            conn.execute(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._db_path)

    def save(self, session: Session) -> None:
        """セッションを upsert する（各ターン確定時に呼ぶ）。"""
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO sessions (id, created_at, status, data)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    created_at = excluded.created_at,
                    status = excluded.status,
                    data = excluded.data
                """,
                (
                    session.id,
                    session.created_at,
                    session.status,
                    session.model_dump_json(),
                ),
            )

    def get(self, session_id: str) -> Session | None:
        """ID でセッションを取得する。無ければ None。"""
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT data FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            return None
        return Session.model_validate_json(row[0])

    def list(self) -> list[Session]:
        """全セッションを新しい順に返す。"""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT data FROM sessions ORDER BY created_at DESC").fetchall()
        return [Session.model_validate_json(row[0]) for row in rows]
