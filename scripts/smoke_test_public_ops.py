import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen


BASE_URL = os.getenv("LUOMOCORE_BASE_URL", "http://127.0.0.1:8787").rstrip("/")
FORBIDDEN_MARKERS = ("token", "secret", "password", "api_key", "authorization", "/opt/", "/app/data")


def fetch(path: str, method: str = "GET") -> tuple[int, str, str]:
    request = Request(BASE_URL + path, method=method, headers={"User-Agent": "luomocore-smoke"})
    try:
        with urlopen(request, timeout=10) as response:
            body = response.read().decode("utf-8", errors="replace")
            return response.status, body, response.headers.get("content-type", "")
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return exc.code, body, exc.headers.get("content-type", "")


def assert_public(path: str) -> str:
    status, body, _ = fetch(path)
    assert status == 200, f"{path} returned {status}"
    lowered = body.lower()
    leaked = [marker for marker in FORBIDDEN_MARKERS if marker in lowered]
    assert not leaked, f"{path} leaked sensitive marker(s): {leaked}"
    return body


def main() -> None:
    assert_public("/")
    assert_public("/status")
    status, body, content_type = fetch("/api/public/status")
    assert status == 200, f"/api/public/status returned {status}"
    assert "application/json" in content_type, "public status did not return JSON"
    payload = json.loads(body)
    assert payload.get("status"), "public status missing status"
    assert fetch("/admin")[0] in {401, 403}, "/admin should require authentication"
    assert fetch("/settings")[0] in {401, 403}, "/settings should require authentication"
    assert fetch("/brain")[0] in {401, 403}, "/brain should require authentication"
    print("smoke_test_public_ops: ok")


if __name__ == "__main__":
    main()
