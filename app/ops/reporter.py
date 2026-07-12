import argparse
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.brain.models import BrainEvent
from app.brain.store import add_event, count_today_events, now_iso
from app.config import ensure_dirs, settings
from app.init_db import init_db
from app.ops.metrics import collect_metrics_safe, metrics_json


def _date() -> str:
    return datetime.now(ZoneInfo(settings.timezone)).date().isoformat()


def save_metrics_snapshot(metrics: dict) -> None:
    init_db()
    load = metrics.get("load_avg") or [0, 0, 0]
    docker = metrics.get("docker") or {}
    with sqlite3.connect(settings.db_path) as conn:
        conn.execute(
            """
            INSERT INTO metrics_snapshots(created_at, cpu_percent, memory_percent, disk_percent,
            load_1, load_5, load_15, docker_running, docker_exited, raw_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now_iso(),
                metrics.get("cpu_percent"),
                metrics.get("memory_percent"),
                metrics.get("disk_percent"),
                load[0],
                load[1],
                load[2],
                docker.get("running"),
                docker.get("exited"),
                metrics_json(metrics),
            ),
        )
        conn.commit()


def _latest_astrbot_snapshot() -> sqlite3.Row | None:
    with sqlite3.connect(settings.db_path) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT * FROM astrbot_snapshots ORDER BY created_at DESC, id DESC LIMIT 1").fetchone()


def _astrbot_status(snapshot: sqlite3.Row | None) -> str:
    if not snapshot:
        return "Offline"
    last_seen = datetime.fromisoformat(snapshot["created_at"])
    if last_seen < datetime.now(ZoneInfo(settings.timezone)).replace(second=0, microsecond=0):
        # The report is daily; a stale but same-day snapshot is still useful, so do not overstate here.
        pass
    if not snapshot["webui_reachable"]:
        return "Critical"
    if not snapshot["api_reachable"] or snapshot["recent_error_count"] or snapshot["restart_count"]:
        return "Warning"
    return "Online"


def _astrbot_report_section() -> str:
    snapshot = _latest_astrbot_snapshot()
    if not snapshot:
        return """## AstrBot 状态

- 实例：暂无上报
- 服务器：-
- 最近上报：-
- 容器状态：-
- WebUI：unknown
- API：unknown
- Bots：0
- Plugins：0
- Providers：0
- MCP：0
- Skills：0
- 最近错误：0
- 风险提示：Direct API 尚未产生快照，请检查 ASTRBOT_ENABLED 和 ASTRBOT_BASE_URL。
"""
    status = _astrbot_status(snapshot)
    risk = "当前运行稳定，继续观察。" if status == "Online" else "存在异常或 Agent 上报不完整，请查看 /astrbot。"
    return f"""## AstrBot 状态

- 实例：{snapshot['instance_name']}
- 服务器：{snapshot['server_name'] or '-'}
- 最近上报：{snapshot['created_at']}
- 容器状态：{snapshot['container_status'] or '-'}
- WebUI：{'reachable' if snapshot['webui_reachable'] else 'unreachable'}
- API：{'reachable' if snapshot['api_reachable'] else 'unreachable'}
- Bots：{snapshot['bot_count']}
- Plugins：{snapshot['plugin_count']}
- Providers：{snapshot['provider_count']}
- MCP：{snapshot['mcp_count']}
- Skills：{snapshot['skill_count']}
- 最近错误：{snapshot['recent_error_count']}
- 最近 WARNING：{snapshot['recent_warning_count']}
- 风险提示：{risk}
"""


def generate_daily_report(report_date: str | None = None) -> Path:
    ensure_dirs()
    init_db()
    date = report_date or _date()
    metrics = collect_metrics_safe()
    save_metrics_snapshot(metrics)
    docker = metrics.get("docker", {})
    logs = metrics.get("log_events", {})
    event_count = count_today_events(date)
    markdown = f"""# LuomoCore Daily Report - {date}

## 今日服务器状态

- CPU 平均占用：{metrics.get('cpu_percent', 0)}%
- 内存占用：{metrics.get('memory_percent', 0)}%
- 磁盘使用率：{metrics.get('disk_percent', 0)}%
- Load Average：{', '.join(map(str, metrics.get('load_avg', [])))}
- Docker 运行容器：{docker.get('running', 0) if docker.get('available', True) else '不可用'}
- Docker 异常容器：{docker.get('exited', 0) if docker.get('available', True) else '不可用'}

## 今日异常事件

- HTTP 4xx：{metrics.get('http_errors', {}).get('4xx', 0)}
- HTTP 5xx：{metrics.get('http_errors', {}).get('5xx', 0)}
- 服务重启：{logs.get('service_restart', 0)}
- SSH 异常登录：{logs.get('failed_password', 0) + logs.get('ssh_invalid_user', 0)}
- 其他异常：{logs.get('docker_exited', 0) + logs.get('out_of_memory', 0) + logs.get('permission_denied', 0)}

## 今日项目活动

- 项目：LuomoCore
- 今日 Commit：见 Brain 事件流
- 重要变更：自动采集、日报生成和远程服务监控持续运行。

## Brain 记忆摘要

- 今日新增事件：{event_count}
- 重要记录：请查看 /brain
- 待处理事项：持续观察异常趋势

{_astrbot_report_section()}

## Cloudflare / 网络状态

- 域名：{settings.domain}
- Tunnel / DNS 状态：通过 Cloudflare Tunnel 暴露
- HTTPS 状态：由 Cloudflare 提供

## AI 运维建议

- 建议 1：持续关注 HTTP 5xx、SSH 异常登录和 AstrBot 错误数。
- 建议 2：如 Docker 状态不可用，请检查 docker.sock 只读挂载权限。
- 建议 3：定期备份 SQLite 数据库、日报和 Cloudflare 变更记录。
"""
    path = settings.report_dir / f"{date}.md"
    path.write_text(markdown, encoding="utf-8")
    summary = f"{date} report generated: CPU {metrics.get('cpu_percent', 0)}%, MEM {metrics.get('memory_percent', 0)}%."
    with sqlite3.connect(settings.db_path) as conn:
        conn.execute(
            """
            INSERT INTO daily_reports(report_date, markdown_path, summary, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(report_date) DO UPDATE SET markdown_path=excluded.markdown_path,
            summary=excluded.summary, created_at=excluded.created_at
            """,
            (date, str(path), summary, now_iso()),
        )
        conn.commit()
    add_event(BrainEvent(
        source="ops",
        project="LuomoCore",
        event_type="daily_summary",
        title=f"Daily report generated for {date}",
        content=summary,
        severity="info",
        tags="daily,ops",
        raw_ref=str(path),
    ))
    return path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if args.once:
        print(generate_daily_report())


if __name__ == "__main__":
    main()
