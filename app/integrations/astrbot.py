import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import requests

from app.brain.models import BrainEvent
from app.brain.store import add_event
from app.config import settings
from app.init_db import init_db
from app.utils.redact import redact_json, redact_text


ENDPOINTS = {
    "bot_count": "/astrbot/bots",
    "plugin_count": "/astrbot/plugins",
}


def direct_api_enabled() -> bool:
    return settings.astrbot_enabled.lower() == "true" and settings.astrbot_mode == "direct_api" and bool(settings.astrbot_base_url)


def poll_direct_api_once() -> sqlite3.Row | None:
    if not direct_api_enabled():
        return None
    snapshot = collect_direct_api_snapshot()
    row = store_snapshot(snapshot)
    record_snapshot_event(row, source_mode="direct_api")
    return row


def collect_direct_api_snapshot() -> dict[str, Any]:
    base_url = settings.astrbot_base_url.rstrip("/")
    headers = {}
    if settings.astrbot_api_key:
        headers["X-API-Key"] = settings.astrbot_api_key
        headers["X-AstrBot-API-Key"] = settings.astrbot_api_key
    if settings.astrbot_openapi_token:
        headers["Authorization"] = f"Bearer {settings.astrbot_openapi_token}"
        headers["X-OpenAPI-Token"] = settings.astrbot_openapi_token
        headers["X-API-Token"] = settings.astrbot_openapi_token
    elif settings.astrbot_api_key:
        headers["Authorization"] = f"Bearer {settings.astrbot_api_key}"
    raw: dict[str, Any] = {"mode": "direct_api", "base_url": base_url}
    webui_reachable = request_ok(base_url + "/", headers)
    api_reachable, openapi = request_json(base_url + "/openapi.json", headers)
    raw["openapi"] = openapi
    counts = {
        "bot_count": 0,
        "plugin_count": 0,
        "provider_count": 0,
        "mcp_count": 0,
        "skill_count": 0,
    }
    for key, path in ENDPOINTS.items():
        ok, payload = request_json(base_url + path, headers)
        raw[key] = payload
        if ok and key in counts:
            counts[key] = count_payload(payload)
    summary = "AstrBot Direct API reachable." if webui_reachable else "AstrBot Direct API base URL is not reachable."
    if not settings.astrbot_api_key or not settings.astrbot_openapi_token:
        summary += " AstrBot credentials are not fully configured; protected endpoint counts may be unavailable."
    return {
        "instance_name": settings.astrbot_name or "atri",
        "server_name": "atri-api.luomo.moe",
        "container_status": "external-api",
        "restart_count": 0,
        "cpu_percent": 0.0,
        "memory_mb": 0.0,
        "webui_reachable": webui_reachable,
        "api_reachable": api_reachable,
        "recent_error_count": 0 if webui_reachable and api_reachable else 1,
        "recent_warning_count": 0 if settings.astrbot_api_key and settings.astrbot_openapi_token else 1,
        "summary": summary,
        "raw": redact_json(raw),
        **counts,
    }


def request_ok(url: str, headers: dict[str, str]) -> bool:
    try:
        response = requests.get(url, headers=headers, timeout=settings.astrbot_timeout_seconds)
        return response.status_code < 500
    except Exception:
        return False


def request_json(url: str, headers: dict[str, str]) -> tuple[bool, Any]:
    try:
        response = requests.get(url, headers=headers, timeout=settings.astrbot_timeout_seconds)
        if response.status_code >= 400:
            return False, {"status_code": response.status_code}
        try:
            return True, response.json()
        except ValueError:
            return True, {"content_type": response.headers.get("content-type", ""), "text": response.text[:200]}
    except Exception as exc:
        return False, {"error": redact_text(exc)}


def count_payload(payload: Any) -> int:
    if isinstance(payload, list):
        return len(payload)
    if isinstance(payload, dict):
        for key in ("data", "items", "result", "results", "bots", "plugins", "providers", "servers", "skills"):
            if isinstance(payload.get(key), list):
                return len(payload[key])
        return 1 if payload else 0
    return 0


def store_snapshot(snapshot: dict[str, Any]) -> sqlite3.Row:
    init_db()
    created_at = datetime.now(ZoneInfo(settings.timezone)).isoformat(timespec="seconds")
    raw_json = json.dumps(redact_json(snapshot), ensure_ascii=False, sort_keys=True)
    with sqlite3.connect(settings.db_path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            INSERT INTO astrbot_snapshots(created_at, instance_name, server_name, container_status,
            restart_count, cpu_percent, memory_mb, webui_reachable, api_reachable, bot_count,
            plugin_count, provider_count, mcp_count, skill_count, recent_error_count,
            recent_warning_count, summary, raw_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                created_at,
                snapshot.get("instance_name") or settings.astrbot_name or "atri",
                snapshot.get("server_name"),
                snapshot.get("container_status"),
                int(snapshot.get("restart_count") or 0),
                float(snapshot.get("cpu_percent") or 0),
                float(snapshot.get("memory_mb") or 0),
                1 if snapshot.get("webui_reachable") else 0,
                1 if snapshot.get("api_reachable") else 0,
                int(snapshot.get("bot_count") or 0),
                int(snapshot.get("plugin_count") or 0),
                int(snapshot.get("provider_count") or 0),
                int(snapshot.get("mcp_count") or 0),
                int(snapshot.get("skill_count") or 0),
                int(snapshot.get("recent_error_count") or 0),
                int(snapshot.get("recent_warning_count") or 0),
                snapshot.get("summary"),
                raw_json,
            ),
        )
        status_text = snapshot_status(snapshot)
        existing = conn.execute(
            "SELECT id FROM monitored_services WHERE name = ? AND service_type = 'astrbot'",
            (snapshot.get("instance_name") or settings.astrbot_name or "atri",),
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE monitored_services
                SET server_name = ?, endpoint = ?, enabled = 1, last_seen = ?, status = ?
                WHERE id = ?
                """,
                (snapshot.get("server_name"), settings.astrbot_base_url, created_at, status_text, existing["id"]),
            )
        else:
            conn.execute(
                """
                INSERT INTO monitored_services(name, service_type, server_name, endpoint, enabled, last_seen, status, created_at)
                VALUES (?, 'astrbot', ?, ?, 1, ?, ?, ?)
                """,
                (snapshot.get("instance_name") or settings.astrbot_name or "atri", snapshot.get("server_name"), settings.astrbot_base_url, created_at, status_text, created_at),
            )
        conn.commit()
        return conn.execute("SELECT * FROM astrbot_snapshots ORDER BY id DESC LIMIT 1").fetchone()


def snapshot_status(snapshot: dict[str, Any]) -> str:
    if not snapshot.get("webui_reachable"):
        return "critical"
    if not snapshot.get("api_reachable") or int(snapshot.get("recent_error_count") or 0) > 0:
        return "warning"
    return "online"


def record_snapshot_event(snapshot: sqlite3.Row, source_mode: str = "direct_api") -> None:
    status_text = "online"
    if not snapshot["webui_reachable"]:
        status_text = "critical"
    elif not snapshot["api_reachable"] or snapshot["recent_error_count"]:
        status_text = "warning"
    if status_text != "online":
        with sqlite3.connect(settings.db_path) as conn:
            conn.row_factory = sqlite3.Row
            last_alert = conn.execute(
                """
                SELECT created_at FROM events
                WHERE source = 'astrbot' AND severity IN ('warning', 'critical')
                ORDER BY created_at DESC LIMIT 1
                """
            ).fetchone()
        if last_alert and datetime.fromisoformat(last_alert["created_at"]) >= datetime.now(ZoneInfo(settings.timezone)) - timedelta(minutes=15):
            return
        add_event(BrainEvent(
            source="astrbot",
            project="AstrBot",
            event_type="ops_alert",
            title=f"AstrBot {source_mode} status: {status_text}",
            content=snapshot["summary"],
            severity="critical" if status_text == "critical" else "warning",
            tags=f"astrbot,{source_mode}",
            raw_ref=f"astrbot_snapshot:{snapshot['id']}",
        ))
        return
    with sqlite3.connect(settings.db_path) as conn:
        conn.row_factory = sqlite3.Row
        last = conn.execute(
            """
            SELECT created_at FROM events
            WHERE source = 'astrbot' AND severity = 'notice'
            ORDER BY created_at DESC LIMIT 1
            """
        ).fetchone()
    if not last or datetime.fromisoformat(last["created_at"]) < datetime.now(ZoneInfo(settings.timezone)) - timedelta(hours=6):
        add_event(BrainEvent(
            source="astrbot",
            project="AstrBot",
            event_type="ops_alert",
            title="AstrBot Direct API online",
            content=snapshot["summary"],
            severity="notice",
            tags=f"astrbot,{source_mode}",
            raw_ref=f"astrbot_snapshot:{snapshot['id']}",
        ))
