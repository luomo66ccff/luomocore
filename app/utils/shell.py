import subprocess

from app.utils.redact import redact_text


def run_command(args: list[str], timeout: int = 15) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False)
        return proc.returncode, redact_text(proc.stdout), redact_text(proc.stderr)
    except Exception as exc:
        return 1, "", redact_text(exc)
