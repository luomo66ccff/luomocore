import base64
import hashlib
import hmac
import secrets
import time
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials, HTTPBearer, HTTPAuthorizationCredentials

from app.config import settings


basic_security = HTTPBasic(auto_error=False)
bearer_security = HTTPBearer(auto_error=False)
SESSION_COOKIE = "luomocore_session"
SESSION_MAX_AGE_SECONDS = 60 * 60 * 12


def _session_secret() -> str:
    return settings.local_admin_token or settings.admin_password


def _session_signature(payload: str) -> str:
    secret = _session_secret()
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def create_session_cookie(username: str) -> str:
    expires_at = int(time.time()) + SESSION_MAX_AGE_SECONDS
    payload = f"{username}:{expires_at}"
    encoded_payload = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")
    return f"{encoded_payload}.{_session_signature(encoded_payload)}"


def verify_session_cookie(token: str | None) -> str | None:
    if not token or "." not in token or not _session_secret():
        return None
    encoded_payload, _, signature = token.partition(".")
    expected = _session_signature(encoded_payload)
    if not secrets.compare_digest(signature, expected):
        return None
    try:
        payload = base64.urlsafe_b64decode(encoded_payload.encode("ascii")).decode("utf-8")
        username, expires_at = payload.rsplit(":", 1)
        if int(expires_at) < int(time.time()):
            return None
    except (ValueError, UnicodeDecodeError):
        return None
    if not secrets.compare_digest(username, settings.admin_username):
        return None
    return username


def verify_password(username: str, password: str) -> bool:
    if not settings.admin_password:
        return False
    username_ok = secrets.compare_digest(username, settings.admin_username)
    password_ok = secrets.compare_digest(password, settings.admin_password)
    return username_ok and password_ok


def verify_basic(
    request: Request,
    credentials: Annotated[HTTPBasicCredentials | None, Depends(basic_security)],
) -> str:
    session_username = verify_session_cookie(request.cookies.get(SESSION_COOKIE))
    if session_username:
        return session_username
    if credentials is None or not settings.admin_password:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, headers={"WWW-Authenticate": "Basic"})
    if not verify_password(credentials.username, credentials.password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, headers={"WWW-Authenticate": "Basic"})
    return credentials.username


def verify_api_token(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_security)]) -> None:
    if credentials is None or not settings.local_admin_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)
    if not secrets.compare_digest(credentials.credentials, settings.local_admin_token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)


def is_browser_request(request: Request) -> bool:
    return "text/html" in request.headers.get("accept", "")
