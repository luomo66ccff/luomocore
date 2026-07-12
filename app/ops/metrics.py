import json
import os
import shutil
from typing import Any

import psutil

from app.brain.models import BrainEvent
from app.brain.store import add_event
from app.ops.log_parser import analyze_logs
from app.utils.shell import run_command


def docker_status() -> dict[str, Any]:
    try:
        import docker

        client = docker.from_env()
        containers = client.containers.list(all=True)
        return {
            "available": True,
            "running": sum(1 for item in containers if item.status == "running"),
            "exited": sum(1 for item in containers if item.status == "exited"),
        }
    except Exception as exc:
        return {"available": False, "running": 0, "exited": 0, "error": str(exc)}


def systemd_status() -> dict[str, str]:
    services = [item.strip() for item in os.getenv("SYSTEMD_SERVICES", "").split(",") if item.strip()]
    if not services or not shutil.which("systemctl"):
        return {}
    result: dict[str, str] = {}
    for service in services:
        code, out, err = run_command(["systemctl", "is-active", service])
        result[service] = out.strip() if code == 0 else (err.strip() or "unavailable")
    return result


def collect_metrics() -> dict[str, Any]:
    try:
        load = os.getloadavg()
    except OSError:
        load = (0.0, 0.0, 0.0)
    try:
        disk_percent = psutil.disk_usage("/").percent
    except Exception:
        disk_percent = 0.0
    try:
        net = psutil.net_io_counters()
        network = {"bytes_sent": net.bytes_sent, "bytes_recv": net.bytes_recv}
    except Exception:
        network = {"bytes_sent": 0, "bytes_recv": 0}
    logs = analyze_logs()
    data = {
        "cpu_percent": psutil.cpu_percent(interval=0.2),
        "memory_percent": psutil.virtual_memory().percent,
        "disk_percent": disk_percent,
        "load_avg": [round(value, 2) for value in load],
        "network": network,
        "docker": docker_status(),
        "systemd": systemd_status(),
        "http_errors": {"4xx": logs.get("4xx", 0), "5xx": logs.get("5xx", 0)},
        "log_events": logs,
    }
    return data


def collect_metrics_safe() -> dict[str, Any]:
    try:
        return collect_metrics()
    except Exception as exc:
        add_event(BrainEvent(
            source="ops",
            event_type="ops_alert",
            title="Metric collection failed",
            content=str(exc),
            severity="warning",
            tags="ops,metrics",
        ))
        return {
            "cpu_percent": 0.0,
            "memory_percent": 0.0,
            "disk_percent": 0.0,
            "load_avg": [0.0, 0.0, 0.0],
            "docker": {"available": False, "running": 0, "exited": 0},
            "http_errors": {"4xx": 0, "5xx": 0},
            "log_events": {},
        }


def metrics_json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True)
