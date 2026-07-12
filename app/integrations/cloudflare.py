from app.brain.models import BrainEvent
from app.brain.store import add_event


def record_cloudflare_change(title: str, content: str, backup_path: str | None = None) -> int:
    return add_event(BrainEvent(
        source="cloudflare",
        project="LuomoCore",
        event_type="cloudflare_change",
        title=title,
        content=content,
        severity="notice",
        tags="cloudflare,dns",
        raw_ref=backup_path,
    ))
