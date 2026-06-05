"""SessionStore の CRUD と再読込（設計書 §14）。"""

from __future__ import annotations

from pathlib import Path

from interview_trainer.schemas import CandidateProfile, InterviewStage, Session
from interview_trainer.store import SessionStore


def _session(session_id: str, *, status: str = "in_progress", created_at: str) -> Session:
    return Session(
        id=session_id,
        profile=CandidateProfile(job_category="エンジニア", interview_stage=InterviewStage.FIRST),
        turns=[],
        status=status,
        created_at=created_at,
    )


def test_save_and_get_roundtrip(tmp_path: Path) -> None:
    store = SessionStore(str(tmp_path / "s.db"))
    session = _session("abc", created_at="2026-01-01T00:00:00+00:00")

    store.save(session)
    loaded = store.get("abc")

    assert loaded is not None
    assert loaded.id == "abc"
    assert loaded.profile.job_category == "エンジニア"


def test_get_missing_returns_none(tmp_path: Path) -> None:
    store = SessionStore(str(tmp_path / "s.db"))
    assert store.get("nope") is None


def test_save_upserts(tmp_path: Path) -> None:
    store = SessionStore(str(tmp_path / "s.db"))
    session = _session("abc", created_at="2026-01-01T00:00:00+00:00")
    store.save(session)

    session.status = "completed"
    store.save(session)

    loaded = store.get("abc")
    assert loaded is not None
    assert loaded.status == "completed"
    assert len(store.list()) == 1  # 重複行が増えない


def test_list_orders_by_created_at_desc(tmp_path: Path) -> None:
    store = SessionStore(str(tmp_path / "s.db"))
    store.save(_session("old", created_at="2026-01-01T00:00:00+00:00"))
    store.save(_session("new", created_at="2026-02-01T00:00:00+00:00"))

    ids = [s.id for s in store.list()]
    assert ids == ["new", "old"]


def test_reopen_persists(tmp_path: Path) -> None:
    """別インスタンスで開き直しても読める（永続化）。"""
    db = str(tmp_path / "s.db")
    SessionStore(db).save(_session("abc", created_at="2026-01-01T00:00:00+00:00"))

    reopened = SessionStore(db)
    assert reopened.get("abc") is not None
