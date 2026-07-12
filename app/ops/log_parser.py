import re
from pathlib import Path


LOG_ROOTS = [
    Path("/host/var/log/nginx"),
    Path("/host/var/log/caddy"),
    Path("/host/var/log/syslog"),
    Path("/host/var/log/auth.log"),
]

HTTP_STATUS_RE = re.compile(r"\s([1-5][0-9]{2})\s")
PATTERNS = {
    "service_restart": re.compile(r"restart|restarted|starting", re.I),
    "failed_password": re.compile(r"failed password", re.I),
    "ssh_invalid_user": re.compile(r"invalid user", re.I),
    "docker_exited": re.compile(r"docker.*exited|container.*exited", re.I),
    "out_of_memory": re.compile(r"out of memory|oom", re.I),
    "permission_denied": re.compile(r"permission denied", re.I),
}


def _iter_log_files() -> list[Path]:
    files: list[Path] = []
    for root in LOG_ROOTS:
        if root.is_file():
            files.append(root)
        elif root.is_dir():
            files.extend(path for path in root.glob("*.log") if path.is_file())
            files.extend(path for path in root.glob("access*") if path.is_file())
            files.extend(path for path in root.glob("error*") if path.is_file())
    return files


def analyze_logs(max_lines_per_file: int = 5000) -> dict[str, int]:
    stats = {"4xx": 0, "5xx": 0, **{key: 0 for key in PATTERNS}}
    for path in _iter_log_files():
        try:
            lines = path.read_text(errors="ignore").splitlines()[-max_lines_per_file:]
        except Exception:
            continue
        for line in lines:
            status = HTTP_STATUS_RE.search(line)
            if status:
                code = int(status.group(1))
                if 400 <= code <= 499:
                    stats["4xx"] += 1
                elif 500 <= code <= 599:
                    stats["5xx"] += 1
            for key, pattern in PATTERNS.items():
                if pattern.search(line):
                    stats[key] += 1
    return stats
