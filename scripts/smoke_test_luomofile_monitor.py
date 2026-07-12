import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen


BASE_URL = os.getenv("LUOMOCORE_BASE_URL", "http://127.0.0.1:8787").rstrip("/")


def fetch_json(path: str) -> tuple[int, dict]:
    request = Request(BASE_URL + path, headers={"User-Agent": "luomocore-smoke"})
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        text = exc.read().decode("utf-8", errors="replace")
        raise AssertionError(f"{path} returned {exc.code}: {text[:200]}")


def main() -> None:
    status, payload = fetch_json("/api/public/status/components")
    assert status == 200, f"components returned {status}"
    components = payload.get("components") or []
    slugs = {item.get("slug") for item in components}
    expected = {"luomofile-web", "luomofile-health", "luomofile-storage", "luomofile-upload"}
    missing = expected - slugs
    assert not missing, f"missing LuomoFile components: {sorted(missing)}"
    for item in components:
        if str(item.get("slug", "")).startswith("luomofile-"):
            text = json.dumps(item, ensure_ascii=False).lower()
            assert "luomofile-hub" not in text and ":8791" not in text, "internal LuomoFile target leaked"
            assert item.get("status") in {"operational", "maintenance", "degraded", "partial_outage", "major_outage"}
    print("smoke_test_luomofile_monitor: ok")


if __name__ == "__main__":
    main()
