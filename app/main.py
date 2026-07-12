import sqlite3
import os
import json
import secrets
import html
import re
from pathlib import Path
from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo

import markdown
from fastapi import Depends, FastAPI, Form, Header, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict

from app.auth import (
    SESSION_COOKIE,
    SESSION_MAX_AGE_SECONDS,
    create_session_cookie,
    verify_api_token,
    verify_basic,
    verify_password,
)
from app.brain.ingestor import configured_repos, scan_git_repos
from app.brain.models import BrainEvent
from app.brain.store import add_event, list_events
from app.config import ensure_dirs, settings
from app.init_db import init_db
from app.ops.metrics import collect_metrics_safe
from app.ops.reporter import generate_daily_report
from app.ops.scheduler import start_scheduler
from app.status_monitor import (
    add_incident_update,
    calculate_overall_status,
    create_incident,
    ensure_status_schema,
    get_public_components,
    get_public_metrics_summary,
    get_public_status_summary,
    get_recent_public_incidents,
    get_status_history,
    list_admin_components,
    list_admin_incidents,
    resolve_incident,
    run_luomofile_status_checks_once,
    run_status_checks_once,
    seed_default_components,
    toggle_component,
    update_component,
)
from app.utils.redact import redact_json, redact_text
from app.error_redirect import error_redirect_middleware


app = FastAPI(title="LuomoCore", version="0.1.0")
templates = Jinja2Templates(directory="app/web/templates")
app.mount("/static", StaticFiles(directory="app/web/static"), name="static")
app.middleware("http")(error_redirect_middleware)
_scheduler = None


class BrainEventPayload(BaseModel):
    source: str
    project: str | None = None
    event_type: str
    title: str
    content: str | None = None
    severity: str = "info"
    tags: str | None = None
    raw_ref: str | None = None


class AstrBotSnapshotPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    instance_name: str = "astrbot-main"
    server_name: str | None = None
    mode: str | None = None
    status: str | None = None
    container_status: str | None = None
    restart_count: int | None = 0
    cpu_percent: float | None = 0
    memory_mb: float | None = 0
    webui_reachable: bool | None = False
    api_reachable: bool | None = False
    bot_count: int | None = 0
    plugin_count: int | None = 0
    provider_count: int | None = 0
    mcp_count: int | None = 0
    skill_count: int | None = 0
    recent_error_count: int | None = 0
    recent_warning_count: int | None = 0
    summary: str | None = None
    host: dict | None = None
    runtime: dict | None = None
    api: dict | None = None
    logs: dict | None = None
    raw: dict | None = None


MEMORY_EVENT_TYPES = {"manual_note", "deploy", "codex_action", "ops_alert", "git_commit", "cloudflare_change"}
SEVERITIES = ["info", "notice", "warning", "critical"]


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.on_event("startup")
def startup() -> None:
    global _scheduler
    ensure_dirs()
    init_db()
    ensure_status_schema()
    seed_default_components()
    run_status_checks_once()
    if _scheduler is None:
        _scheduler = start_scheduler()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.head("/health")
def health_head() -> Response:
    return Response(status_code=200, media_type="application/json")


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse("login.html", {"request": request, "error": False})


@app.post("/login", response_class=HTMLResponse)
def login_submit(request: Request, username: str = Form(...), password: str = Form(...)):
    if not verify_password(username, password):
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "error": True},
            status_code=status.HTTP_401_UNAUTHORIZED,
        )
    response = RedirectResponse("/admin", status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        create_session_cookie(username),
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        secure=True,
        samesite="lax",
    )
    return response


@app.get("/logout")
@app.post("/logout")
def logout():
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE)
    return response


@app.get("/", response_class=HTMLResponse)
def public_home(request: Request):
    summary = get_public_status_summary()
    components = get_public_components()
    incidents = get_recent_public_incidents(limit=5)
    history = get_status_history(days=30)
    with _connect() as conn:
        reports_rows = conn.execute("SELECT * FROM daily_reports ORDER BY report_date DESC LIMIT 5").fetchall()
    return templates.TemplateResponse("public_home.html", {
        "request": request,
        "summary": summary,
        "components": components,
        "incidents": incidents,
        "history": history,
        "reports": reports_rows,
        "routes": {"enabled": 9, "disabled": 0, "documented": 9},
    })


@app.head("/")
def index_head() -> Response:
    return Response(status_code=200, media_type="text/html")


@app.get("/admin", response_class=HTMLResponse)
def index(request: Request, _: str = Depends(verify_basic)):
    metrics = collect_metrics_safe()
    events = list_events(limit=10)
    warning_events = _warning_events_today()
    latest_report = _latest_report()
    score = _stability_score(metrics, warning_events)
    today_errors = sum(metrics.get("http_errors", {}).values())
    today = _today()
    today_event_count = _count_events_since(today)
    today_commit_count = _sum_today_commits()
    report_ready = latest_report is not None and latest_report["report_date"] == today.isoformat()
    repo_errors = _repo_errors()
    astrbot_snapshot = _latest_astrbot_snapshot()
    return templates.TemplateResponse("index.html", {
        "request": request,
        "metrics": metrics,
        "events": events,
        "warning_events": warning_events[:5],
        "latest_report": latest_report,
        "score": score,
        "risk_level": _risk_level(score),
        "today_errors": today_errors,
        "today_event_count": today_event_count,
        "today_commit_count": today_commit_count,
        "report_ready": report_ready,
        "advice": _advice(warning_events, repo_errors),
        "astrbot_snapshot": astrbot_snapshot,
        "astrbot_status": _astrbot_status(astrbot_snapshot),
    })


@app.head("/admin")
def admin_head(_: str = Depends(verify_basic)) -> Response:
    return Response(status_code=200, media_type="text/html")


@app.get("/steambot")
def steambot_module(_: str = Depends(verify_basic)):
    return RedirectResponse("https://steambot.luomo.moe", status_code=302)


@app.get("/internal/health")
def internal_health(_: str = Depends(verify_basic)):
    metrics = collect_metrics_safe()
    return {
        "status": "ok",
        "service": "LuomoCore",
        "domain": settings.domain,
        "db_exists": settings.db_path.exists(),
        "report_count": _report_count(),
        "metrics": metrics,
    }


@app.post("/api/remote/astrbot/snapshot")
def receive_astrbot_snapshot(payload: AstrBotSnapshotPayload, authorization: str | None = Header(None)):
    if not settings.remote_agent_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not secrets.compare_digest(token, settings.remote_agent_token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)

    snapshot = _store_astrbot_snapshot(payload)
    _record_astrbot_event(snapshot)
    return {"ok": True}


@app.get("/status", response_class=HTMLResponse)
def status_page(request: Request):
    components = get_public_components()
    return templates.TemplateResponse("status.html", {
        "request": request,
        "summary": get_public_status_summary(),
        "components": components,
        "overall": calculate_overall_status(components),
        "history": get_status_history(days=90),
        "incidents": get_recent_public_incidents(limit=10),
    })


@app.head("/status")
def status_head() -> Response:
    return Response(status_code=200, media_type="text/html")


@app.get("/status/history", response_class=HTMLResponse)
def status_history_page(request: Request, days: int = 90):
    return templates.TemplateResponse("status_history.html", {
        "request": request,
        "history": get_status_history(days=days),
        "days": max(1, min(int(days or 90), 90)),
    })


@app.head("/status/history")
def status_history_head() -> Response:
    return Response(status_code=200, media_type="text/html")


@app.get("/api/public/status")
def api_public_status():
    return get_public_status_summary()


@app.get("/api/public/status/components")
def api_public_status_components():
    return {"components": get_public_components()}


@app.get("/api/public/status/history")
def api_public_status_history(days: int = 90):
    return {"history": get_status_history(days=days)}


@app.get("/api/public/status/incidents")
def api_public_status_incidents():
    return {"incidents": get_recent_public_incidents(limit=10)}


@app.get("/api/public/metrics/summary")
def api_public_metrics_summary():
    return get_public_metrics_summary()


@app.get("/reports", response_class=HTMLResponse)
def reports(request: Request):
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM daily_reports ORDER BY report_date DESC").fetchall()
    return templates.TemplateResponse("reports.html", {"request": request, "reports": rows})


@app.head("/reports")
def reports_head() -> Response:
    return Response(status_code=200, media_type="text/html")


@app.get("/reports/today", response_class=HTMLResponse)
def report_today(request: Request):
    today = _today().isoformat()
    path = settings.report_dir / f"{today}.md"
    if not path.exists():
        report_html = markdown.markdown(html.escape(f"# LuomoCore Daily Report - {today}\n\nToday's report has not been generated yet."))
        return templates.TemplateResponse("report_detail.html", {
            "request": request,
            "report_date": today,
            "report_html": report_html,
        })
    return templates.TemplateResponse("report_detail.html", {
        "request": request,
        "report_date": today,
        "report_html": _public_report_html(path),
    })


@app.head("/reports/today")
def report_today_head() -> Response:
    return Response(status_code=200, media_type="text/html")


@app.get("/api/public/reports/today")
def api_public_report_today():
    today = _today().isoformat()
    with _connect() as conn:
        report = conn.execute("SELECT * FROM daily_reports WHERE report_date = ?", (today,)).fetchone()
    if not report:
        return {
            "report_date": today,
            "summary": "Today's report has not been generated yet.",
            "markdown": "",
            "generated": False,
        }
    path = settings.report_dir / f"{today}.md"
    body = redact_text(path.read_text(encoding="utf-8")) if path.exists() else ""
    body = re.sub(r"/(?:opt|app|home|root)/[^\s)]+", "[path redacted]", body)
    return {
        "report_date": today,
        "summary": report["summary"] or "",
        "markdown": body,
        "generated": True,
    }


@app.post("/reports/generate")
def reports_generate(_: str = Depends(verify_basic)):
    generate_daily_report()
    return RedirectResponse("/reports/today", status_code=303)


@app.get("/reports/{report_date}", response_class=HTMLResponse)
def report_detail(report_date: str, request: Request):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", report_date):
        raise HTTPException(status_code=404, detail="Report not found")
    path = settings.report_dir / f"{report_date}.md"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Report not found")
    report_html = _public_report_html(path)
    return templates.TemplateResponse("report_detail.html", {
        "request": request,
        "report_date": report_date,
        "report_html": report_html,
    })


@app.head("/reports/{report_date}")
def report_detail_head(report_date: str) -> Response:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", report_date):
        raise HTTPException(status_code=404, detail="Report not found")
    if not (settings.report_dir / f"{report_date}.md").exists():
        raise HTTPException(status_code=404, detail="Report not found")
    return Response(status_code=200, media_type="text/html")


@app.get("/brain", response_class=HTMLResponse)
def brain(request: Request, project: str | None = None, event_type: str | None = None,
          severity: str | None = None, q: str | None = None, quick: str | None = None,
          limit: int = 50, added: str | None = None, _: str = Depends(verify_basic)):
    events = _brain_events(project, event_type, severity, q, quick, limit)
    return templates.TemplateResponse("brain.html", {
        "request": request,
        "event_groups": _group_events(events),
        "filters": {"project": project or "", "event_type": event_type or "", "severity": severity or "", "q": q or "", "quick": quick or "all", "limit": limit},
        "event_types": ["", "manual_note", "deploy", "codex_action", "ops_alert", "git_commit", "cloudflare_change", "daily_summary", "backup"],
        "severities": ["", *SEVERITIES],
        "memory_event_types": sorted(MEMORY_EVENT_TYPES),
        "added": added == "1",
    })


@app.post("/brain/memory")
def add_memory(
    project: str = Form(""),
    event_type: str = Form("manual_note"),
    title: str = Form(...),
    content: str = Form(""),
    severity: str = Form("info"),
    tags: str = Form(""),
    _: str = Depends(verify_basic),
):
    if event_type not in MEMORY_EVENT_TYPES:
        event_type = "manual_note"
    if severity not in SEVERITIES:
        severity = "info"
    add_event(BrainEvent(
        source="manual",
        project=project.strip() or None,
        event_type=event_type,
        title=title.strip(),
        content=content.strip() or None,
        severity=severity,
        tags=tags.strip() or None,
    ))
    return RedirectResponse("/brain?added=1", status_code=303)


@app.get("/repos", response_class=HTMLResponse)
def repos(request: Request, _: str = Depends(verify_basic)):
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM monitored_repos ORDER BY name").fetchall()
    return templates.TemplateResponse("repos.html", {"request": request, "repos": rows})


@app.post("/repos/scan")
def repos_scan(_: str = Depends(verify_basic)):
    scan_git_repos()
    return RedirectResponse("/repos?scanned=1", status_code=303)


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, _: str = Depends(verify_basic)):
    return templates.TemplateResponse("settings.html", {"request": request, "status": _settings_status()})


@app.get("/astrbot", response_class=HTMLResponse)
def astrbot_page(request: Request, _: str = Depends(verify_basic)):
    snapshot = _latest_astrbot_snapshot()
    events = _astrbot_events(limit=10)
    service = _astrbot_service()
    return templates.TemplateResponse("astrbot.html", {
        "request": request,
        "snapshot": snapshot,
        "status": _astrbot_status(snapshot),
        "events": events,
        "service": service,
    })


@app.get("/admin/status", response_class=HTMLResponse)
def admin_status(request: Request, checked: str | None = None, _: str = Depends(verify_basic)):
    return templates.TemplateResponse("admin_status.html", {
        "request": request,
        "summary": get_public_status_summary(),
        "components": list_admin_components(),
        "incidents": list_admin_incidents(limit=5),
        "checked": checked == "1",
    })


@app.post("/admin/status/check-now")
def admin_status_check_now(_: str = Depends(verify_basic)):
    run_status_checks_once()
    return RedirectResponse("/admin/status?checked=1", status_code=303)


@app.post("/admin/status/check-luomofile")
def admin_status_check_luomofile(_: str = Depends(verify_basic)):
    run_luomofile_status_checks_once()
    return RedirectResponse("/admin/status?checked=1", status_code=303)


@app.post("/admin/reports/generate-today")
def admin_reports_generate_today(_: str = Depends(verify_basic)):
    generate_daily_report()
    return RedirectResponse("/reports/today", status_code=303)


@app.post("/admin/cleanup/check")
def admin_cleanup_check(_: str = Depends(verify_basic)):
    add_event(BrainEvent(
        source="ops",
        project="LuomoCore",
        event_type="ops_alert",
        title="Cleanup check requested",
        content="Manual cleanup check route invoked. No destructive action was performed.",
        severity="info",
        tags="cleanup,manual",
    ))
    return RedirectResponse("/admin/status?checked=1", status_code=303)


@app.get("/admin/status/components", response_class=HTMLResponse)
def admin_status_components(request: Request, _: str = Depends(verify_basic)):
    return templates.TemplateResponse("admin_status_components.html", {
        "request": request,
        "components": list_admin_components(),
    })


@app.post("/admin/status/components/{component_id}/toggle")
def admin_status_component_toggle(component_id: int, _: str = Depends(verify_basic)):
    toggle_component(component_id)
    return RedirectResponse("/admin/status/components", status_code=303)


@app.post("/admin/status/components/{component_id}/update")
def admin_status_component_update(
    component_id: int,
    name: str = Form(...),
    description: str = Form(""),
    public: str | None = Form(None),
    critical: str | None = Form(None),
    sort_order: int = Form(100),
    _: str = Depends(verify_basic),
):
    update_component(component_id, name, description, public == "1", critical == "1", sort_order)
    return RedirectResponse("/admin/status/components", status_code=303)


@app.get("/admin/status/incidents", response_class=HTMLResponse)
def admin_status_incidents(request: Request, _: str = Depends(verify_basic)):
    return templates.TemplateResponse("admin_status_incidents.html", {
        "request": request,
        "incidents": list_admin_incidents(limit=30),
    })


@app.post("/admin/status/incidents/create")
def admin_status_incident_create(
    title: str = Form(...),
    severity: str = Form("minor"),
    message: str = Form(""),
    public: str | None = Form(None),
    _: str = Depends(verify_basic),
):
    create_incident(redact_text(title), severity, redact_text(message), public == "1")
    return RedirectResponse("/admin/status/incidents", status_code=303)


@app.post("/admin/status/incidents/{incident_id}/update")
def admin_status_incident_update(
    incident_id: int,
    status_value: str = Form("monitoring"),
    message: str = Form(""),
    public: str | None = Form(None),
    _: str = Depends(verify_basic),
):
    add_incident_update(incident_id, status_value, redact_text(message), public == "1")
    return RedirectResponse("/admin/status/incidents", status_code=303)


@app.post("/admin/status/incidents/{incident_id}/resolve")
def admin_status_incident_resolve(
    incident_id: int,
    message: str = Form(""),
    _: str = Depends(verify_basic),
):
    resolve_incident(incident_id, redact_text(message))
    return RedirectResponse("/admin/status/incidents", status_code=303)


@app.post("/api/brain/event")
def api_add_event(payload: BrainEventPayload, _: None = Depends(verify_api_token)):
    event_id = add_event(BrainEvent(**payload.model_dump()))
    return {"ok": True, "id": event_id}


def _connect() -> sqlite3.Connection:
    init_db()
    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _latest_report():
    with _connect() as conn:
        return conn.execute("SELECT * FROM daily_reports ORDER BY report_date DESC LIMIT 1").fetchone()


def _public_report_html(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    text = redact_text(text)
    text = re.sub(r"(?i)(bearer\s+)[a-z0-9._\-]+", r"\1********", text)
    text = re.sub(r"(?i)(api[_-]?key\s*[:=]\s*)\S+", r"\1********", text)
    text = re.sub(r"(?i)(token\s*[:=]\s*)\S+", r"\1********", text)
    text = re.sub(r"(?i)(password\s*[:=]\s*)\S+", r"\1********", text)
    text = re.sub(r"/(?:opt|app|home|root)/[^\s)]+", "[path redacted]", text)
    safe_markdown = html.escape(text)
    return markdown.markdown(safe_markdown, extensions=["extra", "tables"])


def _store_astrbot_snapshot(payload: AstrBotSnapshotPayload) -> sqlite3.Row:
    created_at = datetime.now(ZoneInfo(settings.timezone)).isoformat(timespec="seconds")
    raw = redact_json(payload.model_dump())
    raw_json = json.dumps(raw, ensure_ascii=False, sort_keys=True)
    api = payload.api or {}
    runtime = payload.runtime or {}
    logs = payload.logs or {}
    mode = payload.mode or payload.container_status or "remote-agent"
    webui_reachable = _first_bool(api.get("webui_reachable"), payload.webui_reachable, False)
    api_reachable = _first_bool(api.get("api_reachable"), api.get("openapi_reachable"), payload.api_reachable, False)
    bot_count = _first_value(api.get("bot_count"), payload.bot_count)
    plugin_count = _first_value(api.get("plugin_count"), payload.plugin_count)
    provider_count = _first_value(api.get("provider_count"), payload.provider_count)
    mcp_count = _first_value(api.get("mcp_count"), payload.mcp_count)
    skill_count = _first_value(api.get("skill_count"), payload.skill_count)
    restart_count = _first_value(runtime.get("restart_count"), payload.restart_count)
    cpu_percent = _first_value(runtime.get("cpu_percent"), payload.cpu_percent)
    memory_mb = _first_value(runtime.get("memory_mb"), payload.memory_mb)
    recent_error_count = _first_value(logs.get("recent_error_count"), payload.recent_error_count)
    recent_warning_count = _first_value(logs.get("recent_warning_count"), payload.recent_warning_count)
    with _connect() as conn:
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
                payload.instance_name,
                payload.server_name,
                mode,
                restart_count,
                cpu_percent,
                memory_mb,
                1 if webui_reachable else 0,
                1 if api_reachable else 0,
                bot_count,
                plugin_count,
                provider_count,
                mcp_count,
                skill_count,
                recent_error_count,
                recent_warning_count,
                payload.summary,
                raw_json,
            ),
        )
        status_text = _astrbot_status_from_payload(payload)
        endpoint = payload.mode or "remote-agent"
        existing = conn.execute(
            "SELECT id FROM monitored_services WHERE name = ? AND service_type = 'astrbot'",
            (payload.instance_name,),
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE monitored_services
                SET server_name = ?, endpoint = ?, enabled = 1, last_seen = ?, status = ?
                WHERE id = ?
                """,
                (payload.server_name, endpoint, created_at, status_text, existing["id"]),
            )
        else:
            conn.execute(
                """
                INSERT INTO monitored_services(name, service_type, server_name, endpoint, enabled, last_seen, status, created_at)
                VALUES (?, 'astrbot', ?, ?, 1, ?, ?, ?)
                """,
                (payload.instance_name, payload.server_name, endpoint, created_at, status_text, created_at),
            )
        conn.commit()
        return conn.execute("SELECT * FROM astrbot_snapshots ORDER BY id DESC LIMIT 1").fetchone()


def _first_value(*values):
    for value in values:
        if value is not None:
            return value
    return None


def _first_bool(*values) -> bool:
    for value in values:
        if value is not None:
            return bool(value)
    return False


def _astrbot_status_from_payload(payload: AstrBotSnapshotPayload) -> str:
    if payload.status in {"online", "warning", "critical"}:
        return payload.status
    api = payload.api or {}
    logs = payload.logs or {}
    runtime = payload.runtime or {}
    webui_reachable = _first_bool(api.get("webui_reachable"), payload.webui_reachable, False)
    api_reachable = _first_bool(api.get("api_reachable"), api.get("openapi_reachable"), payload.api_reachable, False)
    recent_error_count = int(_first_value(logs.get("recent_error_count"), payload.recent_error_count, 0) or 0)
    restart_count = int(_first_value(runtime.get("restart_count"), payload.restart_count, 0) or 0)
    if not webui_reachable:
        return "critical"
    if not api_reachable or recent_error_count > 0 or restart_count > 0:
        return "warning"
    return "online"


def _record_astrbot_event(snapshot: sqlite3.Row) -> None:
    status_text = _astrbot_status(snapshot)
    raw = _astrbot_raw(snapshot)
    source_mode = raw.get("mode") or snapshot["container_status"] or "remote-agent"
    if status_text in {"Warning", "Critical", "Offline"}:
        add_event(BrainEvent(
            source="astrbot",
            project="AstrBot",
            event_type="ops_alert",
            title=f"AstrBot {source_mode} status: {status_text}",
            content=snapshot["summary"] or f"{snapshot['instance_name']} reported {status_text}.",
            severity="critical" if status_text in {"Critical", "Offline"} else "warning",
            tags=f"astrbot,{source_mode}",
            raw_ref=f"astrbot_snapshot:{snapshot['id']}",
        ))
        return
    last_notice = None
    with _connect() as conn:
        last_notice = conn.execute(
            """
            SELECT created_at FROM events
            WHERE source = 'astrbot' AND event_type = 'ops_alert' AND severity = 'notice'
            ORDER BY created_at DESC LIMIT 1
            """
        ).fetchone()
    if not last_notice or datetime.fromisoformat(last_notice["created_at"]) < datetime.now(ZoneInfo(settings.timezone)) - timedelta(hours=6):
        add_event(BrainEvent(
            source="astrbot",
            project="AstrBot",
            event_type="ops_alert",
            title=f"AstrBot {source_mode} online",
            content=snapshot["summary"] or "AstrBot remote snapshot received normally.",
            severity="notice",
            tags=f"astrbot,{source_mode}",
            raw_ref=f"astrbot_snapshot:{snapshot['id']}",
        ))


def _latest_astrbot_snapshot():
    with _connect() as conn:
        row = conn.execute("SELECT * FROM astrbot_snapshots ORDER BY created_at DESC, id DESC LIMIT 1").fetchone()
    if not row:
        return None
    item = dict(row)
    raw = {}
    if item.get("raw_json"):
        try:
            raw = json.loads(item["raw_json"])
        except (TypeError, ValueError):
            raw = {}
    item["raw"] = raw
    item["mode"] = raw.get("mode") or item.get("container_status") or "unknown"
    item["host"] = raw.get("host") or {}
    item["runtime"] = raw.get("runtime") or {}
    item["api"] = raw.get("api") or {}
    item["logs"] = raw.get("logs") or {}
    return item


def _astrbot_service():
    with _connect() as conn:
        return conn.execute("SELECT * FROM monitored_services WHERE service_type = 'astrbot' ORDER BY last_seen DESC LIMIT 1").fetchone()


def _astrbot_events(limit: int = 10):
    with _connect() as conn:
        return conn.execute(
            "SELECT * FROM events WHERE source = 'astrbot' OR project = 'AstrBot' ORDER BY created_at DESC, id DESC LIMIT ?",
            (limit,),
        ).fetchall()


def _astrbot_status(snapshot) -> str:
    if not snapshot:
        return "Offline"
    raw = _astrbot_raw(snapshot)
    raw_status = raw.get("status")
    if raw_status == "online":
        return "Online"
    if raw_status == "warning":
        return "Warning"
    if raw_status == "critical":
        return "Critical"
    last_seen = datetime.fromisoformat(snapshot["created_at"])
    if last_seen < datetime.now(ZoneInfo(settings.timezone)) - timedelta(minutes=5):
        return "Offline"
    if not snapshot["webui_reachable"]:
        return "Critical"
    if not snapshot["api_reachable"] or snapshot["recent_error_count"] or snapshot["restart_count"]:
        return "Warning"
    return "Online"


def _astrbot_raw(snapshot) -> dict:
    if not snapshot:
        return {}
    if isinstance(snapshot, dict):
        return snapshot.get("raw") or {}
    try:
        raw_json = snapshot["raw_json"]
    except (KeyError, TypeError, IndexError):
        return {}
    if not raw_json:
        return {}
    try:
        return json.loads(raw_json)
    except (TypeError, ValueError):
        return {}


def _today() -> date:
    return datetime.now(ZoneInfo(settings.timezone)).date()


def _format_event(row: sqlite3.Row) -> dict:
    item = dict(row)
    created = datetime.fromisoformat(item["created_at"])
    today = _today()
    event_date = created.date()
    if event_date == today:
        item["friendly_time"] = f"今天 {created:%H:%M}"
    elif event_date == today - timedelta(days=1):
        item["friendly_time"] = f"昨天 {created:%H:%M}"
    else:
        item["friendly_time"] = created.strftime("%Y-%m-%d %H:%M")
    item["date_label"] = "今天" if event_date == today else ("昨天" if event_date == today - timedelta(days=1) else event_date.isoformat())
    content = item.get("content") or ""
    item["summary"] = content if len(content) <= 180 else content[:180] + "..."
    return item


def _group_events(events: list[sqlite3.Row]) -> list[dict]:
    groups: list[dict] = []
    current = None
    for row in events:
        item = _format_event(row)
        if current is None or current["date"] != item["date_label"]:
            current = {"date": item["date_label"], "events": []}
            groups.append(current)
        current["events"].append(item)
    return groups


def _brain_events(project, event_type, severity, q, quick, limit):
    limit = max(1, min(int(limit or 50), 200))
    today = _today().isoformat()
    sql = "SELECT * FROM events WHERE 1=1"
    params: list[object] = []
    if project:
        sql += " AND project = ?"; params.append(project)
    if event_type:
        sql += " AND event_type = ?"; params.append(event_type)
    if severity:
        sql += " AND severity = ?"; params.append(severity)
    if q:
        sql += " AND (title LIKE ? OR content LIKE ? OR tags LIKE ?)"; params.extend([f"%{q}%"] * 3)
    if quick == "today":
        sql += " AND created_at LIKE ?"; params.append(f"{today}%")
    elif quick == "warning":
        sql += " AND severity IN ('warning','critical')"
    elif quick == "git":
        sql += " AND event_type = 'git_commit'"
    elif quick == "deploy":
        sql += " AND event_type = 'deploy'"
    elif quick == "cloudflare":
        sql += " AND event_type = 'cloudflare_change'"
    elif quick == "codex":
        sql += " AND event_type = 'codex_action'"
    elif quick == "manual":
        sql += " AND event_type = 'manual_note'"
    sql += " ORDER BY created_at DESC, id DESC LIMIT ?"; params.append(limit)
    with _connect() as conn:
        return conn.execute(sql, params).fetchall()


def _count_events_since(day: date, where: str = "", params: tuple = ()) -> int:
    with _connect() as conn:
        row = conn.execute(f"SELECT COUNT(*) AS c FROM events WHERE created_at LIKE ? {where}", (f"{day.isoformat()}%", *params)).fetchone()
        return int(row["c"])


def _warning_events_today() -> list[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute(
            "SELECT * FROM events WHERE severity IN ('warning','critical') ORDER BY created_at DESC LIMIT 20"
        ).fetchall()


def _sum_today_commits() -> int:
    with _connect() as conn:
        row = conn.execute("SELECT COALESCE(SUM(today_commit_count), 0) AS c FROM monitored_repos").fetchone()
        return int(row["c"] or 0)


def _repo_errors() -> list[str]:
    with _connect() as conn:
        rows = conn.execute("SELECT scan_error FROM monitored_repos WHERE scan_error IS NOT NULL AND scan_error != ''").fetchall()
        return [row["scan_error"] for row in rows]


def _stability_score(metrics: dict, warning_events: list[sqlite3.Row]) -> int:
    score = 100
    for event in warning_events:
        score -= 15 if event["severity"] == "critical" else 5
    docker = metrics.get("docker", {})
    score -= int(docker.get("exited", 0) or 0) * 8
    if float(metrics.get("disk_percent") or 0) > 80:
        score -= 10
    if float(metrics.get("memory_percent") or 0) > 85:
        score -= 8
    score -= int(metrics.get("http_errors", {}).get("5xx", 0) or 0) * 2
    return max(0, score)


def _risk_level(score: int) -> str:
    if score >= 80:
        return "低"
    if score >= 50:
        return "中"
    return "高"


def _advice(warnings, repo_errors) -> list[str]:
    advice = []
    if not warnings:
        advice.append("当前运行稳定，建议继续观察")
    else:
        advice.append("存在 warning / critical 事件，建议优先查看最近异常")
    if repo_errors:
        advice.append("Git Memory 尚未完全启用")
    astrbot = _latest_astrbot_snapshot()
    if _astrbot_status(astrbot) != "Online":
        advice.append("AstrBot Direct API 尚未稳定在线")
    return advice


def _report_count() -> int:
    with _connect() as conn:
        return int(conn.execute("SELECT COUNT(*) AS c FROM daily_reports").fetchone()["c"])


def _settings_value(key: str) -> str:
    with _connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else ""


def _settings_status() -> dict:
    cloudflare_backup = sorted((settings.backup_dir / "cloudflare").glob("*.json"))
    local_backups = sorted((settings.backup_dir / "local").glob("*"))
    with _connect() as conn:
        cf_event = conn.execute("SELECT created_at FROM events WHERE event_type = 'cloudflare_change' ORDER BY created_at DESC LIMIT 1").fetchone()
        backup_event = conn.execute("SELECT created_at, raw_ref FROM events WHERE event_type = 'backup' OR source = 'backup' ORDER BY created_at DESC LIMIT 1").fetchone()
        repo_rows = conn.execute("SELECT enabled, scan_error FROM monitored_repos").fetchall()
        astrbot_count = conn.execute("SELECT COUNT(*) AS c FROM astrbot_snapshots").fetchone()["c"]
        astrbot_last = conn.execute("SELECT created_at FROM astrbot_snapshots ORDER BY created_at DESC LIMIT 1").fetchone()
        astrbot_service = conn.execute("SELECT last_seen, status, endpoint FROM monitored_services WHERE service_type = 'astrbot' ORDER BY last_seen DESC LIMIT 1").fetchone()
        remote_services_count = conn.execute("SELECT COUNT(*) AS c FROM monitored_services WHERE service_type = 'astrbot'").fetchone()["c"]
    configured = len(configured_repos())
    reachable = sum(1 for row in repo_rows if row["enabled"])
    return {
        "basic": {"Domain": settings.domain, "Timezone": settings.timezone},
        "auth": {
            "Admin username": settings.admin_username,
            "Admin credential": "configured" if settings.admin_password else "missing",
            "Local admin credential": "configured" if settings.local_admin_token else "missing",
        },
        "storage": {
            "Data dir": str(settings.data_dir),
            "Report dir": str(settings.report_dir),
            "Backup dir": str(settings.backup_dir),
            "DB exists": "yes" if settings.db_path.exists() else "no",
            "Reports count": _report_count(),
        },
        "cloudflare": {
            "Tunnel enabled": "yes" if os.getenv("CLOUDFLARE_TUNNEL_TOKEN") else "no",
            "Domain": settings.domain,
            "Last cloudflare backup path": str(cloudflare_backup[-1]) if cloudflare_backup else "",
            "Last cloudflare_change event time": cf_event["created_at"] if cf_event else "",
        },
        "git": {
            "Configured repos count": configured,
            "Reachable repos count": reachable,
            "Last scan time": _settings_value("git_last_scan_at"),
            "Last scan errors": _settings_value("git_last_scan_errors"),
        },
        "backup": {
            "Last backup time": backup_event["created_at"] if backup_event else "",
            "Last backup path": backup_event["raw_ref"] if backup_event else "",
            "Backup count": len([item for item in local_backups if item.is_dir()]),
        },
        "astrbot": {
            "ASTRBOT_ENABLED": settings.astrbot_enabled,
            "ASTRBOT_MODE": settings.astrbot_mode,
            "ASTRBOT_NAME": settings.astrbot_name,
            "ASTRBOT_BASE_URL": settings.astrbot_base_url,
            "AstrBot credential": "configured" if settings.astrbot_api_key else "missing",
            "AstrBot OpenAPI credential": "configured" if settings.astrbot_openapi_token else "missing",
            "ASTRBOT_TIMEOUT_SECONDS": settings.astrbot_timeout_seconds,
            "ASTRBOT_POLL_INTERVAL_SECONDS": settings.astrbot_poll_interval_seconds,
            "AstrBot snapshots count": astrbot_count,
            "Last AstrBot snapshot time": astrbot_last["created_at"] if astrbot_last else "",
        },
        "remote_agents": {
            "Remote agent credential": "configured" if settings.remote_agent_token else "missing",
            "Monitored remote services count": remote_services_count,
            "Last seen": astrbot_service["last_seen"] if astrbot_service else "",
            "Last status": astrbot_service["status"] if astrbot_service else "",
            "Last mode": astrbot_service["endpoint"] if astrbot_service else "",
        },
    }
