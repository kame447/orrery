"""Read-only queries against the ORRERY Mail database for the cockpit.

The backend decides which database and which scope to read and passes both in;
this module never imports it. A scope the database cannot prove is refused.
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aiohttp import web

BODY_HEAD_STRIP_RE = re.compile(r"^[#>*\-\s`]+")


def parse_mail_limit(request: web.Request, default: int) -> int:
    raw_limit = request.query.get("limit")
    if raw_limit is None:
        return default
    try:
        limit = int(raw_limit)
    except ValueError as exc:
        raise ValueError("limit must be an integer between 1 and 100") from exc
    if not 1 <= limit <= 100:
        raise ValueError("limit must be an integer between 1 and 100")
    return limit


def mail_excerpt(body_md: str | None) -> str:
    body = (body_md or "").strip()
    first_line = body.split("\n", 1)[0] if body else ""
    return BODY_HEAD_STRIP_RE.sub("", first_line).replace("`", "")[:120]


def mail_connection(database: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


SCOPE_PROJECT = "project"
SCOPE_INSTANCE = "instance"


@dataclass(frozen=True)
class MailScope:
    """How this cockpit names the one Mail project it may read.

    ``project`` keeps the historical human key. ``instance`` is the single-scope
    runtime: the key no longer exists, so the one project row is the scope.
    """

    mode: str = SCOPE_PROJECT
    project_key: str | None = None
    mail_instance_id: str | None = None


class MailScopeUnavailable(RuntimeError):
    """The configured Mail DB cannot prove the dashboard's reported scope."""


def parse_scope_mode(payload: Any) -> str:
    """Read scope_mode from a dashboard /api/version answer.

    Older Telemetry does not send the field; that answer means the historical
    project scope, never an error.
    """
    mode = payload.get("scope_mode") if isinstance(payload, dict) else None
    return SCOPE_INSTANCE if mode == SCOPE_INSTANCE else SCOPE_PROJECT


def mail_project_filter(
    connection: sqlite3.Connection, scope: MailScope
) -> tuple[str, tuple[Any, ...]]:
    """The SQL condition for one scope, and its parameters.

    Instance scope is resolved inside the same connection as the read. A
    database that does not hold exactly one project is refused instead of
    guessing one, so two projects can never be mixed into one feed.
    """
    if scope.mode == SCOPE_INSTANCE:
        # Match the advertised instance and cutover marker in the same read
        # snapshot as the message query, including after a cached version reply.
        if scope.mail_instance_id is None:
            raise MailScopeUnavailable("mail_instance_scope_unavailable")
        try:
            connection.execute("BEGIN")
            identity = connection.execute(
                "SELECT instance_id FROM mail_instances WHERE id=1"
            ).fetchone()
            mode = connection.execute(
                "SELECT value FROM namespace_metadata WHERE key='scope_mode'"
            ).fetchone()
        except sqlite3.Error as exc:
            raise MailScopeUnavailable("mail_instance_scope_unavailable") from exc
        if (identity is None or identity[0] != scope.mail_instance_id
                or mode is None or mode[0] != SCOPE_INSTANCE):
            raise MailScopeUnavailable("mail_instance_scope_unavailable")
        ids = [int(row[0]) for row in connection.execute("SELECT id FROM projects LIMIT 2")]
        if len(ids) != 1:
            raise MailScopeUnavailable("scope_not_single_project")
        return "p.id = ?", (ids[0],)
    return "p.human_key = ?", (scope.project_key,)


def aggregate_mail_rows(
    rows: list[sqlite3.Row],
    *,
    include_body: bool = False,
) -> list[dict[str, Any]]:
    messages: dict[int, dict[str, Any]] = {}
    for row in rows:
        message_id = int(row["id"])
        message = messages.get(message_id)
        if message is None:
            message = {
                "id": message_id,
                "ts": row["ts"],
                "sender": row["sender"],
                "recipients": [],
                "subject": row["subject"] or "",
                "importance": (row["importance"] or "normal").lower(),
                "thread_id": row["thread_id"],
            }
            if include_body:
                message["body_md"] = row["body_md"] or ""
            else:
                message["excerpt"] = mail_excerpt(row["body_md"])
            messages[message_id] = message
        if row["recipient"] is not None:
            message["recipients"].append(
                {
                    "name": row["recipient"],
                    "kind": row["recipient_kind"],
                }
            )
    return list(messages.values())


def query_mail_recent(
    limit: int, agent: str | None, scope: MailScope, database: str | Path
) -> list[dict[str, Any]]:
    agent_filter = ""
    extra: list[Any] = []
    if agent:
        agent_filter = """
          AND (
              sa.name = ?
              OR EXISTS (
                  SELECT 1
                  FROM message_recipients filter_mr
                  JOIN agents filter_ra ON filter_ra.id = filter_mr.agent_id
                  WHERE filter_mr.message_id = m.id
                    AND filter_ra.name = ?
              )
          )
        """
        extra.extend((agent, agent))
    extra.append(limit)
    with contextlib.closing(mail_connection(database)) as connection:
        project_filter, project_params = mail_project_filter(connection, scope)
        params = [*project_params, *extra]
        rows = connection.execute(
            f"""
            WITH picked AS (
                SELECT m.id,
                       CAST(strftime('%s', m.created_ts) AS INTEGER) AS ts,
                       m.created_ts,
                       m.subject,
                       m.body_md,
                       m.importance,
                       m.thread_id,
                       sa.name AS sender
                FROM messages m
                JOIN projects p ON p.id = m.project_id
                JOIN agents sa ON sa.id = m.sender_id
                WHERE {project_filter}
                {agent_filter}
                ORDER BY m.created_ts DESC, m.id DESC
                LIMIT ?
            )
            SELECT picked.id,
                   picked.ts,
                   picked.subject,
                   picked.body_md,
                   picked.importance,
                   picked.thread_id,
                   picked.sender,
                   ra.name AS recipient,
                   mr.kind AS recipient_kind
            FROM picked
            LEFT JOIN message_recipients mr ON mr.message_id = picked.id
            LEFT JOIN agents ra ON ra.id = mr.agent_id
            ORDER BY picked.created_ts DESC,
                     picked.id DESC,
                     mr.kind,
                     ra.name
            """,
            params,
        ).fetchall()
    return aggregate_mail_rows(rows)


def query_mail_message(
    message_id: int, scope: MailScope, database: str | Path
) -> dict[str, Any] | None:
    with contextlib.closing(mail_connection(database)) as connection:
        project_filter, project_params = mail_project_filter(connection, scope)
        rows = connection.execute(
            f"""
            SELECT m.id,
                   CAST(strftime('%s', m.created_ts) AS INTEGER) AS ts,
                   m.subject,
                   m.body_md,
                   m.importance,
                   m.thread_id,
                   sa.name AS sender,
                   ra.name AS recipient,
                   mr.kind AS recipient_kind
            FROM messages m
            JOIN projects p ON p.id = m.project_id
            JOIN agents sa ON sa.id = m.sender_id
            LEFT JOIN message_recipients mr ON mr.message_id = m.id
            LEFT JOIN agents ra ON ra.id = mr.agent_id
            WHERE {project_filter}
              AND m.id = ?
            ORDER BY mr.kind, ra.name
            """,
            (*project_params, message_id),
        ).fetchall()
    messages = aggregate_mail_rows(rows, include_body=True)
    return messages[0] if messages else None


def query_mail_thread(
    thread_id: str, limit: int, scope: MailScope, database: str | Path
) -> list[dict[str, Any]]:
    with contextlib.closing(mail_connection(database)) as connection:
        project_filter, project_params = mail_project_filter(connection, scope)
        rows = connection.execute(
            f"""
            WITH picked AS (
                SELECT m.id,
                       CAST(strftime('%s', m.created_ts) AS INTEGER) AS ts,
                       m.created_ts,
                       m.subject,
                       m.body_md,
                       m.importance,
                       m.thread_id,
                       sa.name AS sender
                FROM messages m
                JOIN projects p ON p.id = m.project_id
                JOIN agents sa ON sa.id = m.sender_id
                WHERE {project_filter}
                  AND m.thread_id = ?
                ORDER BY m.created_ts ASC, m.id ASC
                LIMIT ?
            )
            SELECT picked.id,
                   picked.ts,
                   picked.subject,
                   picked.body_md,
                   picked.importance,
                   picked.thread_id,
                   picked.sender,
                   ra.name AS recipient,
                   mr.kind AS recipient_kind
            FROM picked
            LEFT JOIN message_recipients mr ON mr.message_id = picked.id
            LEFT JOIN agents ra ON ra.id = mr.agent_id
            ORDER BY picked.created_ts ASC,
                     picked.id ASC,
                     mr.kind,
                     ra.name
            """,
            (*project_params, thread_id, limit),
        ).fetchall()
    return aggregate_mail_rows(rows)


def mail_sqlite_error(exc: sqlite3.Error) -> web.Response:
    return web.json_response(
        {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "messages": [],
        }
    )


def mail_project_not_configured(*, include_messages: bool) -> web.Response:
    payload: dict[str, Any] = {
        "ok": False,
        "error": "project key not configured",
    }
    if include_messages:
        payload["messages"] = []
    return web.json_response(payload)


def mail_scope_unavailable(*, include_messages: bool, reason: str) -> web.Response:
    """Refuse reads when the local Mail DB cannot prove instance scope."""
    payload: dict[str, Any] = {
        "ok": False,
        "error": reason,
    }
    if include_messages:
        payload["messages"] = []
    return web.json_response(payload, status=409 if reason == "scope_not_single_project" else 503)
