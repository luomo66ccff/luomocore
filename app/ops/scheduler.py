from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.brain.ingestor import refresh_monitored_repos, scan_git_repos
from app.brain.models import BrainEvent
from app.brain.store import add_event
from app.config import settings
from app.ops.log_parser import analyze_logs
from app.ops.reporter import generate_daily_report, save_metrics_snapshot
from app.ops.metrics import collect_metrics_safe
from app.integrations.astrbot import direct_api_enabled, poll_direct_api_once
from app.status_monitor import run_status_checks_once


def _guard(name, fn):
    def wrapped():
        try:
            return fn()
        except Exception as exc:
            add_event(BrainEvent(
                source="scheduler",
                event_type="ops_alert",
                title=f"Scheduled task failed: {name}",
                content=str(exc),
                severity="warning",
                tags="scheduler",
            ))
    return wrapped


def start_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone=settings.timezone)
    scheduler.add_job(_guard("metrics", lambda: save_metrics_snapshot(collect_metrics_safe())),
                      IntervalTrigger(minutes=5), id="metrics", replace_existing=True)
    scheduler.add_job(_guard("git", refresh_monitored_repos),
                      IntervalTrigger(minutes=15), id="git", replace_existing=True)
    scheduler.add_job(_guard("logs", analyze_logs), IntervalTrigger(hours=1), id="logs", replace_existing=True)
    scheduler.add_job(_guard("status_checks", run_status_checks_once),
                      IntervalTrigger(seconds=settings.status_check_interval_seconds),
                      id="status_checks", replace_existing=True)
    if direct_api_enabled():
        scheduler.add_job(_guard("astrbot_direct_api", poll_direct_api_once),
                          IntervalTrigger(seconds=settings.astrbot_poll_interval_seconds),
                          id="astrbot_direct_api", replace_existing=True)
    scheduler.add_job(_guard("daily_report", generate_daily_report),
                      CronTrigger(hour=23, minute=55, timezone=settings.timezone),
                      id="daily_report", replace_existing=True)
    scheduler.start()
    return scheduler
