import re
from urllib.parse import urlsplit, urlunsplit


SENSITIVE_WORDS = ("token", "password", "secret", "key", "cookie", "authorization", "private", "credential")
ASSIGNMENT_RE = re.compile(r"(?i)\b(token|password|secret|key|cookie|authorization|private|credential)\b\s*[:=]\s*([^\s,;]+)")


def redact_text(value: object) -> str:
    text = "" if value is None else str(value)
    text = ASSIGNMENT_RE.sub(lambda m: f"{m.group(1)}=********", text)
    return text


def redact_url(url: str | None) -> str | None:
    if not url:
        return url
    try:
        parts = urlsplit(url)
    except ValueError:
        return redact_text(url)
    if parts.username or parts.password:
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        return urlunsplit((parts.scheme, f"********@{host}", parts.path, parts.query, parts.fragment))
    return redact_text(url)


def is_sensitive_key(key: str) -> bool:
    return any(word in key.lower() for word in SENSITIVE_WORDS)


def redact_json(value):
    if isinstance(value, dict):
        clean = {}
        for key, item in value.items():
            if is_sensitive_key(str(key)):
                clean[key] = "********"
            else:
                clean[key] = redact_json(item)
        return clean
    if isinstance(value, list):
        return [redact_json(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value
