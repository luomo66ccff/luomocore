import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import ensure_dirs
from app.init_db import init_db
from app.status_monitor import ensure_status_schema, run_status_checks_once, seed_default_components


def main() -> None:
    ensure_dirs()
    init_db()
    ensure_status_schema()
    seed_default_components()
    result = run_status_checks_once()
    print(f"checked={result['checked']} failed={result['failed']}")


if __name__ == "__main__":
    main()
