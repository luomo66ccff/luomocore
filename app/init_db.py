import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from app.config import ensure_dirs, settings


SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        source TEXT NOT NULL,
        project TEXT,
        event_type TEXT NOT NULL,
        title TEXT NOT NULL,
        content TEXT,
        severity TEXT DEFAULT 'info',
        tags TEXT,
        raw_ref TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS daily_reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        report_date TEXT NOT NULL UNIQUE,
        markdown_path TEXT NOT NULL,
        summary TEXT,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS monitored_repos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        path TEXT NOT NULL,
        remote_url TEXT,
        enabled INTEGER DEFAULT 1,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS metrics_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        cpu_percent REAL,
        memory_percent REAL,
        disk_percent REAL,
        load_1 REAL,
        load_5 REAL,
        load_15 REAL,
        docker_running INTEGER,
        docker_exited INTEGER,
        raw_json TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS astrbot_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        instance_name TEXT NOT NULL,
        server_name TEXT,
        container_status TEXT,
        restart_count INTEGER,
        cpu_percent REAL,
        memory_mb REAL,
        webui_reachable INTEGER,
        api_reachable INTEGER,
        bot_count INTEGER,
        plugin_count INTEGER,
        provider_count INTEGER,
        mcp_count INTEGER,
        skill_count INTEGER,
        recent_error_count INTEGER,
        recent_warning_count INTEGER,
        summary TEXT,
        raw_json TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS monitored_services (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        service_type TEXT NOT NULL,
        server_name TEXT,
        endpoint TEXT,
        enabled INTEGER DEFAULT 1,
        last_seen TEXT,
        status TEXT,
        created_at TEXT NOT NULL
    )
    """,
]


def init_db() -> None:
    ensure_dirs()
    with sqlite3.connect(settings.db_path) as conn:
        for statement in SCHEMA:
            conn.execute(statement)
        _migrate(conn)
        now = datetime.now(ZoneInfo(settings.timezone)).isoformat(timespec="seconds")
        defaults = {
            "domain": settings.domain,
            "timezone": settings.timezone,
            "initialized_at": now,
        }
        for key, value in defaults.items():
            conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (key, value))
        conn.commit()


def _migrate(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(monitored_repos)").fetchall()}
    additions = {
        "branch": "TEXT",
        "last_commit": "TEXT",
        "last_commit_at": "TEXT",
        "today_commit_count": "INTEGER DEFAULT 0",
        "last_scanned": "TEXT",
        "scan_error": "TEXT",
    }
    for name, ddl in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE monitored_repos ADD COLUMN {name} {ddl}")


if __name__ == "__main__":
    init_db()
