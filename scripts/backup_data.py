import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.brain.models import BrainEvent
from app.brain.store import add_event
from app.config import settings
from app.init_db import init_db


def backup_data() -> Path:
    init_db()
    now = datetime.now(ZoneInfo(settings.timezone))
    root = settings.backup_dir / "local"
    target = root / now.strftime("%Y%m%d-%H%M%S")
    target.mkdir(parents=True, exist_ok=True)

    if settings.db_path.exists():
        shutil.copy2(settings.db_path, target / "luomocore.db")

    reports_target = target / "reports"
    if settings.report_dir.exists():
        shutil.copytree(settings.report_dir, reports_target, dirs_exist_ok=True)

    cutoff = now - timedelta(days=30)
    for item in root.iterdir() if root.exists() else []:
        if not item.is_dir():
            continue
        try:
            item_time = datetime.strptime(item.name, "%Y%m%d-%H%M%S").replace(tzinfo=ZoneInfo(settings.timezone))
        except ValueError:
            continue
        if item_time < cutoff:
            shutil.rmtree(item, ignore_errors=True)

    add_event(BrainEvent(
        source="backup",
        project="LuomoCore",
        event_type="backup",
        title="Local backup completed",
        content="SQLite database and reports were copied to local backup storage.",
        severity="info",
        tags="backup,local",
        raw_ref=str(target),
    ))
    return target


if __name__ == "__main__":
    print(backup_data())
