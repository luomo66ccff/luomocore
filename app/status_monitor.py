import sqlite3
import socket
import time
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests

from app.brain.models import BrainEvent
from app.brain.store import add_event
from app.config import settings
from app.ops.metrics import collect_metrics_safe
from app.utils.redact import redact_text


STATUS_SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS status_components (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        slug TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        description TEXT,
        check_type TEXT NOT NULL DEFAULT 'manual',
        check_target TEXT,
        enabled INTEGER DEFAULT 1,
        public INTEGER DEFAULT 1,
        critical INTEGER DEFAULT 0,
        sort_order INTEGER DEFAULT 100,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS status_checks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        component_id INTEGER NOT NULL,
        checked_at TEXT NOT NULL,
        status TEXT NOT NULL,
        latency_ms INTEGER,
        uptime_ok INTEGER DEFAULT 0,
        summary TEXT,
        raw_error TEXT,
        FOREIGN KEY(component_id) REFERENCES status_components(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS status_incidents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'investigating',
        severity TEXT NOT NULL DEFAULT 'minor',
        started_at TEXT NOT NULL,
        resolved_at TEXT,
        public INTEGER DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS status_incident_updates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        incident_id INTEGER NOT NULL,
        status TEXT NOT NULL,
        message TEXT NOT NULL,
        public INTEGER DEFAULT 1,
        created_at TEXT NOT NULL,
        FOREIGN KEY(incident_id) REFERENCES status_incidents(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS alerts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        slug TEXT NOT NULL UNIQUE,
        service TEXT NOT NULL,
        severity TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active',
        title TEXT NOT NULL,
        message TEXT,
        first_seen_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        resolved_at TEXT
    )
    """,
]

STATUS_RANK = {"operational": 0, "maintenance": 1, "degraded": 2, "partial_outage": 3, "major_outage": 4}


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _now() -> datetime:
    return datetime.now(ZoneInfo(settings.timezone))


def _now_iso() -> str:
    return _now().isoformat(timespec="seconds")


def ensure_status_schema() -> None:
    with _connect() as conn:
        for statement in STATUS_SCHEMA:
            conn.execute(statement)
        conn.commit()


def seed_default_components() -> None:
    ensure_status_schema()
    astrbot_target = (settings.astrbot_base_url.rstrip("/") + "/health") if settings.astrbot_base_url else "https://atri-api.luomo.moe/health"
    luomofile_public = (settings.luomofile_public_url or "https://file.luomo.moe").rstrip("/")
    luomofile_enabled = 1 if str(settings.luomofile_enabled).lower() in {"1", "true", "yes", "on"} else 0
    defaults = [
        ("luomocore-web", "LuomoCore Web", "Public status and private command bridge", "local_health", None, 1, 1, 1, 10),
        ("luomocore-health", "LuomoCore Health API", "Minimal public health endpoint", "local_health", "/health", 1, 1, 1, 20),
        ("cloudflare-tunnel", "Cloudflare Tunnel", "ops.luomo.moe edge reachability", "local_health", None, 1, 1, 1, 30),
        ("astrbot-api", "ATRI AstrBot API", "AstrBot direct API endpoint", "http", astrbot_target, 1, 1, 0, 40),
        ("luomofile-web", f"{settings.luomofile_name} Web", "Public file bridge homepage", "http", luomofile_public + "/", luomofile_enabled, 1, 0, 50),
        ("luomofile-health", f"{settings.luomofile_name} Health API", "Public health endpoint", "luomofile_health", None, luomofile_enabled, 1, 0, 60),
        ("luomofile-storage", f"{settings.luomofile_name} Storage", "Public storage availability", "luomofile_storage", None, luomofile_enabled, 1, 0, 70),
        ("luomofile-upload", f"{settings.luomofile_name} Upload API", "Authenticated upload API availability", "luomofile_upload", None, luomofile_enabled, 1, 0, 80),
        ("luomoapi-health", "LuomoAPI Hub Health", "api.luomo.moe health endpoint", "http", "https://api.luomo.moe/health", 1, 1, 0, 90),
        ("luomoapi-status", "LuomoAPI Hub Status", "api.luomo.moe public status", "http", "https://api.luomo.moe/api/public/status", 1, 1, 0, 100),
        ("terminal-health", "LuomoTerminal Health", "terminal.luomo.moe health endpoint", "http", "https://terminal.luomo.moe/health", 1, 1, 0, 110),
        ("terminal-status", "LuomoTerminal Status", "terminal.luomo.moe public status", "http", "https://terminal.luomo.moe/api/public/status", 1, 1, 0, 120),
        ("atri-health", "ATRI API Health", "atri-api.luomo.moe health endpoint", "http", "https://atri-api.luomo.moe/health", 1, 1, 0, 150),
        ("atri-status", "ATRI API Status", "ATRI Coze bridge health endpoint", "http", "https://atri-api.luomo.moe/coze/health", 1, 1, 0, 160),
        ("server-runtime", "Server Runtime", "CPU and memory operating envelope", "local_health", None, 1, 1, 1, 170),
        ("storage", "Storage", "Root disk capacity", "local_health", None, 1, 1, 1, 180),
        ("server-hk-ssh", "Hong Kong Server", "SSH reachability for hk.luomo.moe", "ssh", "hk.luomo.moe:22", 1, 1, 0, 190),
        ("server-sv-ssh", "Silicon Valley Server", "SSH reachability for sv.luomo.moe", "ssh", "sv.luomo.moe:22", 1, 1, 0, 200),
    ]
    now = _now_iso()
    with _connect() as conn:
        for item in defaults:
            existing = conn.execute("SELECT id FROM status_components WHERE slug = ?", (item[0],)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE status_components
                    SET name = ?, description = ?, check_type = ?, check_target = ?,
                        public = ?, critical = ?, sort_order = ?, updated_at = ?
                    WHERE slug = ?
                    """,
                    (item[1], item[2], item[3], item[4], item[6], item[7], item[8], now, item[0]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO status_components(slug, name, description, check_type, check_target, enabled,
                    public, critical, sort_order, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (*item, now, now),
                )
        conn.commit()


def run_status_checks_once() -> dict[str, int]:
    ensure_status_schema()
    metrics = collect_metrics_safe()
    counts = {"checked": 0, "failed": 0}
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM status_components WHERE enabled = 1 ORDER BY sort_order, name"
        ).fetchall()
        for component in rows:
            result = _check_component(component, metrics)
            if result["status"] in {"partial_outage", "major_outage"}:
                counts["failed"] += 1
            counts["checked"] += 1
            conn.execute(
                """
                INSERT INTO status_checks(component_id, checked_at, status, latency_ms, uptime_ok, summary, raw_error)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    component["id"],
                    _now_iso(),
                    result["status"],
                    result.get("latency_ms"),
                    1 if result["status"] == "operational" else 0,
                    result.get("summary"),
                    redact_text(result.get("raw_error")),
                ),
            )
        conn.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES ('status_last_check_at', ?)",
            (_now_iso(),),
        )
        conn.commit()
    return counts


def run_luomofile_status_checks_once() -> dict[str, int]:
    ensure_status_schema()
    metrics = collect_metrics_safe()
    counts = {"checked": 0, "failed": 0}
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM status_components
            WHERE enabled = 1 AND slug LIKE 'luomofile-%'
            ORDER BY sort_order, name
            """
        ).fetchall()
        for component in rows:
            result = _check_component(component, metrics)
            if result["status"] in {"partial_outage", "major_outage"}:
                counts["failed"] += 1
            counts["checked"] += 1
            conn.execute(
                """
                INSERT INTO status_checks(component_id, checked_at, status, latency_ms, uptime_ok, summary, raw_error)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    component["id"],
                    _now_iso(),
                    result["status"],
                    result.get("latency_ms"),
                    1 if result["status"] == "operational" else 0,
                    result.get("summary"),
                    redact_text(result.get("raw_error")),
                ),
            )
            _sync_component_alert(conn, component["slug"], component["name"], result)
        conn.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES ('luomofile_last_check_at', ?)",
            (_now_iso(),),
        )
        conn.commit()
    return counts


def get_public_status_summary() -> dict:
    components = get_public_components()
    overall = calculate_overall_status(components)
    incidents = get_recent_public_incidents(limit=3)
    return {
        "status": overall,
        "label": _status_label(overall),
        "updated_at": _latest_check_time() or _now_iso(),
        "components_count": len(components),
        "active_incidents": len([item for item in incidents if item["status"] != "resolved"]),
    }


def get_public_components() -> list[dict]:
    ensure_status_schema()
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT c.*, lc.checked_at, lc.status AS current_status, lc.latency_ms, lc.summary AS check_summary
            FROM status_components c
            LEFT JOIN (
                SELECT sc.*
                FROM status_checks sc
                INNER JOIN (
                    SELECT component_id, MAX(id) AS max_id
                    FROM status_checks
                    GROUP BY component_id
                ) latest ON latest.max_id = sc.id
            ) lc ON lc.component_id = c.id
            WHERE c.public = 1 AND c.enabled = 1
            ORDER BY c.sort_order, c.name
            """
        ).fetchall()
    components = []
    for row in rows:
        status_value = row["current_status"] or "operational"
        components.append({
            "id": row["id"],
            "slug": row["slug"],
            "name": row["name"],
            "description": row["description"] or "",
            "status": status_value,
            "status_label": _status_label(status_value),
            "latency_ms": row["latency_ms"],
            "updated_at": row["checked_at"],
            "uptime_90d": calculate_uptime(row["id"], days=90),
            "critical": bool(row["critical"]),
        })
    return components


def get_status_history(days: int = 90) -> list[dict]:
    ensure_status_schema()
    days = max(1, min(int(days or 90), 90))
    today = _now().date()
    start = today - timedelta(days=days - 1)
    with _connect() as conn:
        checks = conn.execute(
            """
            SELECT date(checked_at) AS day, status
            FROM status_checks
            WHERE checked_at >= ?
            """,
            (start.isoformat(),),
        ).fetchall()
        incidents = conn.execute(
            """
            SELECT started_at, resolved_at, severity
            FROM status_incidents
            WHERE public = 1 AND started_at >= ?
            """,
            (start.isoformat(),),
        ).fetchall()
    by_day = {start + timedelta(days=i): "operational" for i in range(days)}
    for row in checks:
        day = date.fromisoformat(row["day"])
        if day in by_day:
            by_day[day] = _worse_status(by_day[day], row["status"])
    for incident in incidents:
        day = datetime.fromisoformat(incident["started_at"]).date()
        if day in by_day:
            outage = "major_outage" if incident["severity"] == "major" else "partial_outage"
            by_day[day] = _worse_status(by_day[day], outage)
    return [
        {"date": day.isoformat(), "status": status_value, "label": _status_label(status_value)}
        for day, status_value in by_day.items()
    ]


def get_recent_public_incidents(limit: int = 10) -> list[dict]:
    ensure_status_schema()
    with _connect() as conn:
        incidents = conn.execute(
            """
            SELECT * FROM status_incidents
            WHERE public = 1
            ORDER BY started_at DESC, id DESC
            LIMIT ?
            """,
            (max(1, min(int(limit or 10), 50)),),
        ).fetchall()
        updates = conn.execute(
            """
            SELECT * FROM status_incident_updates
            WHERE public = 1
            ORDER BY created_at ASC, id ASC
            """
        ).fetchall()
    grouped: dict[int, list[dict]] = {}
    for update in updates:
        grouped.setdefault(update["incident_id"], []).append({
            "status": update["status"],
            "message": update["message"],
            "created_at": update["created_at"],
        })
    return [
        {
            "id": row["id"],
            "title": row["title"],
            "status": row["status"],
            "severity": row["severity"],
            "started_at": row["started_at"],
            "resolved_at": row["resolved_at"],
            "updates": grouped.get(row["id"], []),
        }
        for row in incidents
    ]


def calculate_overall_status(components: list[dict]) -> str:
    if not components:
        return "operational"
    if any(item["status"] == "major_outage" and item.get("critical") for item in components):
        return "major_outage"
    if any(item["status"] in {"major_outage", "partial_outage"} for item in components):
        return "partial_outage"
    if any(item["status"] == "degraded" for item in components):
        return "degraded"
    if any(item["status"] == "maintenance" for item in components):
        return "maintenance"
    return "operational"


def calculate_uptime(component_id: int, days: int = 90) -> float:
    start = (_now() - timedelta(days=max(1, int(days or 90)))).isoformat(timespec="seconds")
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS total, COALESCE(SUM(uptime_ok), 0) AS ok
            FROM status_checks
            WHERE component_id = ? AND checked_at >= ?
            """,
            (component_id, start),
        ).fetchone()
    total = int(row["total"] or 0)
    if total == 0:
        return 100.0
    return round((int(row["ok"] or 0) / total) * 100, 2)


def list_admin_components() -> list[sqlite3.Row]:
    ensure_status_schema()
    with _connect() as conn:
        return conn.execute(
            """
            SELECT c.*, lc.checked_at, lc.status AS current_status, lc.latency_ms, lc.summary AS check_summary, lc.raw_error
            FROM status_components c
            LEFT JOIN (
                SELECT sc.*
                FROM status_checks sc
                INNER JOIN (
                    SELECT component_id, MAX(id) AS max_id
                    FROM status_checks
                    GROUP BY component_id
                ) latest ON latest.max_id = sc.id
            ) lc ON lc.component_id = c.id
            ORDER BY c.sort_order, c.name
            """
        ).fetchall()


def list_admin_incidents(limit: int = 30) -> list[dict]:
    ensure_status_schema()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM status_incidents ORDER BY started_at DESC, id DESC LIMIT ?",
            (max(1, min(int(limit or 30), 100)),),
        ).fetchall()
        updates = conn.execute(
            "SELECT * FROM status_incident_updates ORDER BY created_at ASC, id ASC"
        ).fetchall()
    grouped: dict[int, list[sqlite3.Row]] = {}
    for update in updates:
        grouped.setdefault(update["incident_id"], []).append(update)
    return [{"incident": row, "updates": grouped.get(row["id"], [])} for row in rows]


def get_public_metrics_summary() -> dict:
    metrics = collect_metrics_safe()
    components = get_public_components()
    status_counts: dict[str, int] = {}
    for component in components:
        status_counts[component["status"]] = status_counts.get(component["status"], 0) + 1
    return {
        "status": calculate_overall_status(components),
        "components": status_counts,
        "cpu_percent": metrics.get("cpu_percent"),
        "memory_percent": metrics.get("memory_percent"),
        "disk_percent": metrics.get("disk_percent"),
        "docker": {
            "available": bool((metrics.get("docker") or {}).get("available", True)),
            "running": (metrics.get("docker") or {}).get("running"),
            "exited": (metrics.get("docker") or {}).get("exited"),
        },
    }


def toggle_component(component_id: int) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE status_components SET enabled = CASE enabled WHEN 1 THEN 0 ELSE 1 END, updated_at = ? WHERE id = ?",
            (_now_iso(), component_id),
        )
        conn.commit()


def update_component(component_id: int, name: str, description: str, public: bool, critical: bool, sort_order: int) -> None:
    with _connect() as conn:
        conn.execute(
            """
            UPDATE status_components
            SET name = ?, description = ?, public = ?, critical = ?, sort_order = ?, updated_at = ?
            WHERE id = ?
            """,
            (name.strip(), description.strip(), 1 if public else 0, 1 if critical else 0, int(sort_order), _now_iso(), component_id),
        )
        conn.commit()


def create_incident(title: str, severity: str, message: str, public: bool = True) -> int:
    severity = severity if severity in {"minor", "major", "maintenance"} else "minor"
    now = _now_iso()
    with _connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO status_incidents(title, status, severity, started_at, public, created_at, updated_at)
            VALUES (?, 'investigating', ?, ?, ?, ?, ?)
            """,
            (title.strip(), severity, now, 1 if public else 0, now, now),
        )
        incident_id = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO status_incident_updates(incident_id, status, message, public, created_at)
            VALUES (?, 'investigating', ?, ?, ?)
            """,
            (incident_id, message.strip() or "Incident opened.", 1 if public else 0, now),
        )
        conn.commit()
    add_event(BrainEvent(
        source="status",
        event_type="ops_alert",
        title=f"Status incident opened: {title.strip()}",
        content=message.strip(),
        severity="critical" if severity == "major" else "warning",
        tags="status,incident",
        raw_ref=f"status_incident:{incident_id}",
    ))
    return incident_id


def add_incident_update(incident_id: int, status_value: str, message: str, public: bool = True) -> None:
    status_value = status_value if status_value in {"investigating", "identified", "monitoring", "resolved"} else "monitoring"
    now = _now_iso()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO status_incident_updates(incident_id, status, message, public, created_at) VALUES (?, ?, ?, ?, ?)",
            (incident_id, status_value, message.strip() or "Status updated.", 1 if public else 0, now),
        )
        conn.execute(
            """
            UPDATE status_incidents
            SET status = ?, resolved_at = CASE WHEN ? = 'resolved' THEN ? ELSE resolved_at END, updated_at = ?
            WHERE id = ?
            """,
            (status_value, status_value, now, now, incident_id),
        )
        conn.commit()


def resolve_incident(incident_id: int, message: str = "") -> None:
    add_incident_update(incident_id, "resolved", message or "Incident resolved.", True)


def _check_component(component: sqlite3.Row, metrics: dict) -> dict:
    check_type = component["check_type"]
    slug = component["slug"]
    if check_type == "http":
        return _check_http(component["check_target"])
    if check_type == "ssh":
        return _check_ssh(component["check_target"])
    if check_type == "luomofile_health":
        return _check_luomofile_health()
    if check_type == "luomofile_storage":
        return _check_luomofile_storage()
    if check_type == "luomofile_upload":
        return _check_luomofile_upload()
    if check_type == "local_health":
        if slug == "storage":
            disk = float(metrics.get("disk_percent") or 0)
            if disk >= 90:
                return {"status": "major_outage", "summary": f"Disk usage {disk}%"}
            if disk >= 80:
                return {"status": "degraded", "summary": f"Disk usage {disk}%"}
            return {"status": "operational", "summary": f"Disk usage {disk}%"}
        if slug == "server-runtime":
            memory = float(metrics.get("memory_percent") or 0)
            cpu = float(metrics.get("cpu_percent") or 0)
            if memory >= 95:
                return {"status": "major_outage", "summary": f"Memory usage {memory}%"}
            if memory >= 85 or cpu >= 90:
                return {"status": "degraded", "summary": f"CPU {cpu}%, memory {memory}%"}
            return {"status": "operational", "summary": f"CPU {cpu}%, memory {memory}%"}
        return {"status": "operational", "summary": "Local process is responding"}
    return {"status": "operational", "summary": "Manual component is enabled"}


def _check_ssh(target: str | None) -> dict:
    if not target or ":" not in target:
        return {"status": "degraded", "summary": "Invalid SSH target"}
    host, port_text = target.rsplit(":", 1)
    try:
        port = int(port_text)
    except ValueError:
        return {"status": "degraded", "summary": "Invalid SSH port"}
    timeout = max(2.0, min(float(settings.status_check_interval_seconds) / 12, 8.0))
    start = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            banner = sock.recv(128).decode("utf-8", errors="replace").strip()
        latency = int((time.perf_counter() - start) * 1000)
        if banner.startswith("SSH-"):
            return {"status": "operational", "latency_ms": latency, "summary": f"SSH reachable ({latency}ms)"}
        return {"status": "degraded", "latency_ms": latency, "summary": "SSH port reachable but banner invalid"}
    except OSError as exc:
        return {"status": "major_outage", "summary": "SSH unreachable", "raw_error": str(exc)}


def _check_http(target: str | None) -> dict:
    if not target:
        return {"status": "degraded", "summary": "No target configured"}
    parsed = urlsplit(target)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return {"status": "degraded", "summary": "Invalid target"}
    start = time.perf_counter()
    try:
        response = requests.get(target, timeout=settings.status_check_interval_seconds / 12, allow_redirects=False)
        latency = int((time.perf_counter() - start) * 1000)
        if 200 <= response.status_code < 400:
            return {"status": "operational", "latency_ms": latency, "summary": f"HTTP {response.status_code}"}
        if response.status_code < 500:
            return {"status": "degraded", "latency_ms": latency, "summary": f"HTTP {response.status_code}"}
        return {"status": "major_outage", "latency_ms": latency, "summary": f"HTTP {response.status_code}"}
    except requests.RequestException as exc:
        return {"status": "major_outage", "summary": "Request failed", "raw_error": str(exc)}


def _check_luomofile_health() -> dict:
    return _check_luomofile_json("/health", expect_status_key=False)


def _check_luomofile_storage() -> dict:
    result = _check_luomofile_json("/api/public/storage", expect_status_key=True)
    payload = result.pop("payload", None)
    if result["status"] != "operational" or not isinstance(payload, dict):
        return result
    public_status = str(payload.get("status") or payload.get("storage") or "operational").lower()
    backends = payload.get("backends") if isinstance(payload.get("backends"), list) else []
    levels = [str(item.get("level") or item.get("status") or "operational").lower() for item in backends if isinstance(item, dict)]
    percents = [_as_float(item.get("usage_percent") or item.get("used_percent") or item.get("percent")) for item in backends if isinstance(item, dict)]
    percents = [item for item in percents if item is not None]
    worst_percent = max(percents) if percents else None
    if public_status in {"critical", "major_outage", "unavailable"} or "critical" in levels:
        return {"status": "major_outage", "latency_ms": result.get("latency_ms"), "summary": "Storage unavailable"}
    if worst_percent is not None and worst_percent >= settings.luomofile_storage_critical_percent:
        return {"status": "major_outage", "latency_ms": result.get("latency_ms"), "summary": "Storage usage critical"}
    if public_status in {"degraded", "warning"} or any(level in {"degraded", "warning"} for level in levels):
        return {"status": "degraded", "latency_ms": result.get("latency_ms"), "summary": "Storage degraded"}
    if worst_percent is not None and worst_percent >= settings.luomofile_storage_degraded_percent:
        return {"status": "degraded", "latency_ms": result.get("latency_ms"), "summary": "Storage usage degraded"}
    if worst_percent is not None and worst_percent >= settings.luomofile_storage_warning_percent:
        return {"status": "degraded", "latency_ms": result.get("latency_ms"), "summary": "Storage usage warning"}
    return {"status": "operational", "latency_ms": result.get("latency_ms"), "summary": "Storage available"}


def _check_luomofile_upload() -> dict:
    result = _check_luomofile_json("/api/public/status", expect_status_key=True)
    payload = result.pop("payload", None)
    if result["status"] != "operational" or not isinstance(payload, dict):
        return result
    status_value = str(payload.get("upload") or payload.get("upload_api") or payload.get("status") or "operational").lower()
    if status_value in {"disabled", "unavailable", "major_outage", "critical"}:
        return {"status": "partial_outage", "latency_ms": result.get("latency_ms"), "summary": "Upload API unavailable"}
    if status_value in {"degraded", "warning"}:
        return {"status": "degraded", "latency_ms": result.get("latency_ms"), "summary": "Upload API degraded"}
    return {"status": "operational", "latency_ms": result.get("latency_ms"), "summary": "Upload API reachable"}


def _check_luomofile_json(path: str, expect_status_key: bool) -> dict:
    target = _luomofile_public_target(path)
    start = time.perf_counter()
    try:
        response = requests.get(target, timeout=settings.luomofile_timeout_seconds, allow_redirects=False)
        latency = int((time.perf_counter() - start) * 1000)
        if not (200 <= response.status_code < 400):
            return {"status": "major_outage" if response.status_code >= 500 else "degraded", "latency_ms": latency, "summary": f"HTTP {response.status_code}"}
        payload = response.json()
        if expect_status_key:
            status_value = str(payload.get("status") or "operational").lower()
            if status_value in {"ok", "healthy", "operational"}:
                return {"status": "operational", "latency_ms": latency, "summary": "Endpoint healthy", "payload": payload}
            if status_value in {"degraded", "warning"}:
                return {"status": "degraded", "latency_ms": latency, "summary": "Endpoint degraded", "payload": payload}
            return {"status": "major_outage", "latency_ms": latency, "summary": "Endpoint unavailable", "payload": payload}
        return {"status": "operational", "latency_ms": latency, "summary": "Endpoint healthy", "payload": payload}
    except (ValueError, requests.RequestException) as exc:
        return {"status": "major_outage", "summary": "Request failed", "raw_error": str(exc)}


def _luomofile_public_target(path: str) -> str:
    base = (settings.luomofile_public_url or "https://file.luomo.moe").rstrip("/")
    return base + path


def _as_float(value) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _sync_component_alert(conn: sqlite3.Connection, slug: str, service: str, result: dict) -> None:
    now = _now_iso()
    alert_slug = f"status-{slug}"
    status_value = result.get("status") or "operational"
    if status_value in {"degraded", "partial_outage", "major_outage"}:
        severity = "critical" if status_value == "major_outage" else "warning"
        conn.execute(
            """
            INSERT INTO alerts(slug, service, severity, status, title, message, first_seen_at, last_seen_at)
            VALUES (?, ?, ?, 'active', ?, ?, ?, ?)
            ON CONFLICT(slug) DO UPDATE SET severity=excluded.severity, status='active',
            title=excluded.title, message=excluded.message, last_seen_at=excluded.last_seen_at,
            resolved_at=NULL
            """,
            (alert_slug, service, severity, f"{service} {status_value}", result.get("summary") or "", now, now),
        )
    else:
        conn.execute(
            "UPDATE alerts SET status='resolved', resolved_at=?, last_seen_at=? WHERE slug=? AND status!='resolved'",
            (now, now, alert_slug),
        )


def _latest_check_time() -> str | None:
    with _connect() as conn:
        row = conn.execute("SELECT checked_at FROM status_checks ORDER BY id DESC LIMIT 1").fetchone()
    return row["checked_at"] if row else None


def _worse_status(current: str, candidate: str) -> str:
    return candidate if STATUS_RANK.get(candidate, 0) > STATUS_RANK.get(current, 0) else current


def _status_label(status_value: str) -> str:
    return {
        "operational": "Operational",
        "degraded": "Degraded",
        "partial_outage": "Partial outage",
        "major_outage": "Major outage",
        "maintenance": "Maintenance",
    }.get(status_value, status_value)
