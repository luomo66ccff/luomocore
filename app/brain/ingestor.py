from pathlib import Path

from app.brain.models import BrainEvent
from app.brain.store import add_event, now_iso
from app.config import settings
from app.utils.redact import redact_url
from app.utils.shell import run_command


def configured_repos() -> list[Path]:
    return [Path(item.strip()) for item in settings.git_monitor_repos.split(",") if item.strip()]


def scan_git_repos() -> int:
    import sqlite3
    from app.init_db import init_db

    init_db()
    reachable = 0
    errors: list[str] = []
    today = now_iso()[:10]
    scanned_at = now_iso()
    with sqlite3.connect(settings.db_path) as conn:
        for repo in configured_repos():
            data = _scan_single_repo(repo, today)
            if data["scan_error"]:
                errors.append(f"{repo}: {data['scan_error']}")
            else:
                reachable += 1
                if data["today_commit_count"] > 0:
                    add_event(BrainEvent(
                        source="git",
                        project=repo.name,
                        event_type="git_commit",
                        title=f"{repo.name}: {data['today_commit_count']} commit(s) today",
                        content=data["last_commit"],
                        severity="info",
                        tags="git,commit",
                        raw_ref=data["remote_url"],
                    ))
            existing = conn.execute("SELECT id FROM monitored_repos WHERE path = ?", (str(repo),)).fetchone()
            values = (
                repo.name,
                str(repo),
                data["remote_url"],
                1 if not data["scan_error"] else 0,
                data["branch"],
                data["last_commit"],
                data["last_commit_at"],
                data["today_commit_count"],
                scanned_at,
                data["scan_error"],
            )
            if existing:
                conn.execute(
                    """
                    UPDATE monitored_repos
                    SET name = ?, remote_url = ?, enabled = ?, branch = ?, last_commit = ?,
                        last_commit_at = ?, today_commit_count = ?, last_scanned = ?, scan_error = ?
                    WHERE path = ?
                    """,
                    values[:1] + values[2:] + (str(repo),),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO monitored_repos(name, path, remote_url, enabled, created_at, branch,
                    last_commit, last_commit_at, today_commit_count, last_scanned, scan_error)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    values[:4] + (scanned_at,) + values[4:],
                )
        conn.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
            ("git_last_scan_at", scanned_at),
        )
        conn.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
            ("git_last_scan_errors", "\n".join(errors)),
        )
        conn.commit()
    return reachable


def _scan_single_repo(repo: Path, today: str) -> dict[str, object]:
    result: dict[str, object] = {
        "remote_url": "",
        "branch": "",
        "last_commit": "",
        "last_commit_at": "",
        "today_commit_count": 0,
        "scan_error": "",
    }
    if not repo.exists():
        result["scan_error"] = "Path does not exist or is not mounted into the container."
        return result
    if not (repo / ".git").exists():
        result["scan_error"] = "Path exists but is not a Git repository."
        return result
    code, branch, err = run_command(["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"])
    if code != 0:
        result["scan_error"] = err.strip() or "Unable to read Git branch."
        return result
    _, remote, _ = run_command(["git", "-C", str(repo), "config", "--get", "remote.origin.url"])
    _, count, _ = run_command(["git", "-C", str(repo), "rev-list", "--count", "--since", f"{today} 00:00", "HEAD"])
    _, last, _ = run_command([
        "git", "-C", str(repo), "log", "-1", "--pretty=format:%h%x09%an%x09%ad%x09%s", "--date=iso-strict"
    ])
    last_parts = last.strip().split("\t", 3)
    result["branch"] = branch.strip()
    result["remote_url"] = redact_url(remote.strip()) or ""
    result["today_commit_count"] = int(count.strip() or "0") if count.strip().isdigit() else 0
    if len(last_parts) == 4:
        result["last_commit_at"] = last_parts[2]
        result["last_commit"] = f"{last_parts[0]} · {last_parts[1]} · {last_parts[3]}"
    elif last.strip():
        result["last_commit"] = last.strip()
    return result


def refresh_monitored_repos() -> None:
    scan_git_repos()
