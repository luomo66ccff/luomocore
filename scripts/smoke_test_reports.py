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
            return response.status, response.read().decode("utf-8", errors="replace"), response.headers.get("content-type", "")
    except HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace"), exc.headers.get("content-type", "")


def assert_no_sensitive_markers(path: str, body: str) -> None:
    lowered = body.lower()
    leaked = [marker for marker in FORBIDDEN_MARKERS if marker in lowered]
    assert not leaked, f"{path} leaked sensitive marker(s): {leaked}"


def main() -> None:
    for path in ("/reports", "/reports/today"):
        status, body, _ = fetch(path)
        assert status == 200, f"{path} returned {status}"
        assert_no_sensitive_markers(path, body)
    status, body, content_type = fetch("/api/public/reports/today")
    assert status == 200, f"/api/public/reports/today returned {status}"
    assert "application/json" in content_type, "today report API did not return JSON"
    payload = json.loads(body)
    assert payload.get("report_date"), "today report API missing date"
    assert_no_sensitive_markers("/api/public/reports/today", body)
    assert fetch("/reports/generate", method="POST")[0] in {401, 403}, "report generation should require auth"
    print("smoke_test_reports: ok")


if __name__ == "__main__":
    main()
