import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen


def main() -> None:
    token = os.environ.get("CLOUDFLARE_API_TOKEN")
    zone_id = os.environ.get("CLOUDFLARE_ZONE_ID")
    backup_dir = Path(os.environ.get("BACKUP_DIR", "/app/backups")) / "cloudflare"
    if not token or not zone_id:
        raise SystemExit("Cloudflare token or zone id is not configured.")
    backup_dir.mkdir(parents=True, exist_ok=True)
    req = Request(
        f"https://api.cloudflare.com/client/v4/zones/{zone_id}/dns_records?name=ops.luomo.moe",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urlopen(req, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    path = backup_dir / f"{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(path)


if __name__ == "__main__":
    main()
