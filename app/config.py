import os
from dataclasses import dataclass
from pathlib import Path


SENSITIVE_KEYS = (
    "token",
    "password",
    "secret",
    "key",
    "cookie",
    "authorization",
    "private",
    "credential",
)


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default)


@dataclass(frozen=True)
class Settings:
    domain: str = _env("LUOMOCORE_DOMAIN", "ops.luomo.moe")
    timezone: str = _env("LUOMOCORE_TIMEZONE", "Asia/Tokyo")
    data_dir: Path = Path(_env("DATA_DIR", "/app/data"))
    report_dir: Path = Path(_env("REPORT_DIR", "/app/reports"))
    backup_dir: Path = Path(_env("BACKUP_DIR", "/app/backups"))
    admin_username: str = _env("ADMIN_USERNAME", "luomo")
    admin_password: str = _env("ADMIN_PASSWORD", "")
    local_admin_token: str = _env("LOCAL_ADMIN_TOKEN", "")
    remote_agent_token: str = _env("REMOTE_AGENT_TOKEN", "")
    astrbot_enabled: str = _env("ASTRBOT_ENABLED", "false")
    astrbot_mode: str = _env("ASTRBOT_MODE", "remote_agent")
    astrbot_name: str = _env("ASTRBOT_NAME", "atri")
    astrbot_base_url: str = _env("ASTRBOT_BASE_URL", "")
    astrbot_api_key: str = _env("ASTRBOT_API_KEY", "")
    astrbot_openapi_token: str = _env("ASTRBOT_OPENAPI_TOKEN", "")
    astrbot_timeout_seconds: int = int(_env("ASTRBOT_TIMEOUT_SECONDS", "10") or "10")
    astrbot_poll_interval_seconds: int = int(_env("ASTRBOT_POLL_INTERVAL_SECONDS", "120") or "120")
    luomofile_enabled: str = _env("LUOMOFILE_ENABLED", "true")
    luomofile_name: str = _env("LUOMOFILE_NAME", "LuomoFile Hub")
    luomofile_public_url: str = _env("LUOMOFILE_PUBLIC_URL", "https://file.luomo.moe")
    luomofile_base_url: str = _env("LUOMOFILE_BASE_URL", "")
    luomofile_timeout_seconds: int = int(_env("LUOMOFILE_TIMEOUT_SECONDS", "10") or "10")
    luomofile_storage_warning_percent: int = int(_env("LUOMOFILE_STORAGE_WARNING_PERCENT", "80") or "80")
    luomofile_storage_degraded_percent: int = int(_env("LUOMOFILE_STORAGE_DEGRADED_PERCENT", "90") or "90")
    luomofile_storage_critical_percent: int = int(_env("LUOMOFILE_STORAGE_CRITICAL_PERCENT", "95") or "95")
    status_check_interval_seconds: int = int(_env("STATUS_CHECK_INTERVAL_SECONDS", "120") or "120")
    git_monitor_repos: str = _env("GIT_MONITOR_REPOS", "")
    systemd_services: str = _env("SYSTEMD_SERVICES", "")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "luomocore.db"


settings = Settings()


def ensure_dirs() -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.report_dir.mkdir(parents=True, exist_ok=True)
    (settings.backup_dir / "cloudflare").mkdir(parents=True, exist_ok=True)


def redacted_settings() -> dict[str, str]:
    values = {
        "LUOMOCORE_DOMAIN": settings.domain,
        "LUOMOCORE_TIMEZONE": settings.timezone,
        "DATA_DIR": str(settings.data_dir),
        "REPORT_DIR": str(settings.report_dir),
        "BACKUP_DIR": str(settings.backup_dir),
        "ADMIN_USERNAME": settings.admin_username,
        "ADMIN_PASSWORD": settings.admin_password,
        "LOCAL_ADMIN_TOKEN": settings.local_admin_token,
        "REMOTE_AGENT_TOKEN": settings.remote_agent_token,
        "ASTRBOT_ENABLED": settings.astrbot_enabled,
        "ASTRBOT_MODE": settings.astrbot_mode,
        "ASTRBOT_NAME": settings.astrbot_name,
        "ASTRBOT_BASE_URL": settings.astrbot_base_url,
        "ASTRBOT_API_KEY": settings.astrbot_api_key,
        "ASTRBOT_OPENAPI_TOKEN": settings.astrbot_openapi_token,
        "ASTRBOT_TIMEOUT_SECONDS": str(settings.astrbot_timeout_seconds),
        "ASTRBOT_POLL_INTERVAL_SECONDS": str(settings.astrbot_poll_interval_seconds),
        "LUOMOFILE_ENABLED": settings.luomofile_enabled,
        "LUOMOFILE_NAME": settings.luomofile_name,
        "LUOMOFILE_PUBLIC_URL": settings.luomofile_public_url,
        "LUOMOFILE_BASE_URL": settings.luomofile_base_url,
        "LUOMOFILE_TIMEOUT_SECONDS": str(settings.luomofile_timeout_seconds),
        "LUOMOFILE_STORAGE_WARNING_PERCENT": str(settings.luomofile_storage_warning_percent),
        "LUOMOFILE_STORAGE_DEGRADED_PERCENT": str(settings.luomofile_storage_degraded_percent),
        "LUOMOFILE_STORAGE_CRITICAL_PERCENT": str(settings.luomofile_storage_critical_percent),
        "STATUS_CHECK_INTERVAL_SECONDS": str(settings.status_check_interval_seconds),
        "GIT_MONITOR_REPOS": settings.git_monitor_repos,
        "SYSTEMD_SERVICES": settings.systemd_services,
    }
    return {
        key: "********" if any(marker in key.lower() for marker in SENSITIVE_KEYS) and value else value
        for key, value in values.items()
    }
