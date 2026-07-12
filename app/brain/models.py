from dataclasses import dataclass


VALID_EVENT_TYPES = {
    "git_commit",
    "deploy",
    "ops_alert",
    "manual_note",
    "codex_action",
    "daily_summary",
    "service_restart",
    "dns_change",
    "cloudflare_change",
    "security_event",
    "log_error",
    "system_metric",
    "backup",
}

VALID_SEVERITIES = {"info", "notice", "warning", "critical"}


@dataclass
class BrainEvent:
    source: str
    event_type: str
    title: str
    project: str | None = None
    content: str | None = None
    severity: str = "info"
    tags: str | None = None
    raw_ref: str | None = None
