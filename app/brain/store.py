import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from app.brain.models import BrainEvent, VALID_EVENT_TYPES, VALID_SEVERITIES
from app.config import settings
from app.init_db import init_db
from app.utils.redact import redact_text


def _connect() -> sqlite3.Connection:
    init_db()
    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    return conn


def now_iso() -> str:
    return datetime.now(ZoneInfo(settings.timezone)).isoformat(timespec="seconds")


def add_event(event: BrainEvent) -> int:
    event_type = event.event_type if event.event_type in VALID_EVENT_TYPES else "manual_note"
    severity = event.severity if event.severity in VALID_SEVERITIES else "info"
    with _connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO events(created_at, source, project, event_type, title, content, severity, tags, raw_ref)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now_iso(),
                redact_text(event.source),
                redact_text(event.project),
                event_type,
                redact_text(event.title),
                redact_text(event.content),
                severity,
                redact_text(event.tags),
                redact_text(event.raw_ref),
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def list_events(limit: int = 50, project: str | None = None, event_type: str | None = None,
                severity: str | None = None, q: str | None = None) -> list[sqlite3.Row]:
    sql = "SELECT * FROM events WHERE 1=1"
    params: list[object] = []
    if project:
        sql += " AND project = ?"
        params.append(project)
    if event_type:
        sql += " AND event_type = ?"
        params.append(event_type)
    if severity:
        sql += " AND severity = ?"
        params.append(severity)
    if q:
        sql += " AND (title LIKE ? OR content LIKE ? OR tags LIKE ?)"
        like = f"%{q}%"
        params.extend([like, like, like])
    sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(limit)
    with _connect() as conn:
        return conn.execute(sql, params).fetchall()


def count_today_events(date_prefix: str) -> int:
    with _connect() as conn:
        row = conn.execute("SELECT COUNT(*) AS c FROM events WHERE created_at LIKE ?", (f"{date_prefix}%",)).fetchone()
        return int(row["c"])
