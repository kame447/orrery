"""The cockpit's Mail queries: which rows, in which order, and read only."""
from __future__ import annotations

import contextlib
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import orrery_backend as backend  # noqa: E402


@pytest.fixture
def mail_db(tmp_path, monkeypatch):
    path = tmp_path / "mail.sqlite3"
    with contextlib.closing(sqlite3.connect(path)) as con, con:
        con.executescript("""
            CREATE TABLE projects (id INTEGER PRIMARY KEY, human_key TEXT);
            CREATE TABLE agents (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE messages (id INTEGER PRIMARY KEY, project_id INTEGER, sender_id INTEGER,
                created_ts TEXT, subject TEXT, body_md TEXT, importance TEXT, thread_id TEXT);
            CREATE TABLE message_recipients (message_id INTEGER, agent_id INTEGER, kind TEXT);
            INSERT INTO projects VALUES (1, 'mine'), (2, 'other');
            INSERT INTO agents VALUES (1, 'Lead'), (2, 'Worker'), (3, 'Third'), (4, 'Lead');
            INSERT INTO messages VALUES
                (1, 1, 1, '2026-12-01 00:00:01', 'one', '## `Heading` text' || char(10) || 'rest', 'HIGH', 'plan'),
                (2, 1, 2, '2026-12-01 00:00:02', 'two', 'body', NULL, 'plan'),
                (3, 1, 3, '2026-12-01 00:00:03', 'three', NULL, 'normal', 'side'),
                (4, 2, 4, '2026-12-01 00:00:04', 'foreign', 'body', 'normal', 'plan');
            INSERT INTO message_recipients VALUES
                (1, 2, 'to'), (1, 3, 'cc'), (2, 1, 'to'), (3, 3, 'to'), (4, 4, 'to');
        """)
    monkeypatch.setattr(backend, "MAIL_DB", path)
    monkeypatch.setattr(backend, "MAIL_PROJECT_KEY", "mine")
    return path


def subjects(messages):
    return [message["subject"] for message in messages]


def test_recent_is_newest_first_within_one_project(mail_db):
    messages = backend.query_mail_recent(10, None)
    assert subjects(messages) == ["three", "two", "one"]
    assert subjects(backend.query_mail_recent(2, None)) == ["three", "two"]
    first = messages[-1]
    assert first["recipients"] == [{"name": "Third", "kind": "cc"}, {"name": "Worker", "kind": "to"}]
    assert first["excerpt"] == "Heading text" and first["importance"] == "high"
    assert "body_md" not in first


def test_recent_for_one_agent_holds_only_mail_it_sent_or_received(mail_db):
    assert subjects(backend.query_mail_recent(10, "Lead")) == ["two", "one"]
    assert subjects(backend.query_mail_recent(10, "Third")) == ["three", "one"]
    assert subjects(backend.query_mail_recent(1, "Lead")) == ["two"]
    assert backend.query_mail_recent(10, "Nobody") == []


def test_thread_is_oldest_first_within_one_project(mail_db):
    assert subjects(backend.query_mail_thread("plan", 10)) == ["one", "two"]
    assert subjects(backend.query_mail_thread("plan", 1)) == ["one"]


def test_one_message_from_another_project_is_not_found(mail_db):
    assert backend.query_mail_message(1)["body_md"].startswith("## `Heading`")
    assert backend.query_mail_message(4) is None


def test_queries_cannot_create_or_change_the_database(mail_db, tmp_path, monkeypatch):
    before = mail_db.read_bytes()
    backend.query_mail_recent(10, None)
    assert mail_db.read_bytes() == before
    missing = tmp_path / "missing.sqlite3"
    monkeypatch.setattr(backend, "MAIL_DB", missing)
    with pytest.raises(sqlite3.OperationalError):
        backend.query_mail_recent(10, None)
    assert not missing.exists()
