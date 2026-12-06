"""Post-integration, read-only same-origin preview contract smoke."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import urllib.error
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
manifest = json.loads((ROOT / "integration-inputs.json").read_text())

parser = argparse.ArgumentParser()
parser.add_argument("--base", required=True)
args = parser.parse_args()
base = args.base.rstrip("/")


def get(path):
    try:
        with urllib.request.urlopen(base + path, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


status, raw = get("/api/v1/readiness")
ready = json.loads(raw)
assert status == 200 and ready["storage"] == "postgresql"
assert ready["migration_state"] == "001-016_verified"
status, raw = get("/api/v1/openapi.json")
paths = json.loads(raw)["paths"]
ops = [path for path in paths if path.startswith("/api/v1/ops/kb/packages")]
assert len(ops) == 7
preview = "/api/v1/ops/kb/packages/{package_id}/preview"
assert "get" in paths[preview]
assert "post" in paths["/api/v1/ops/kb/packages/{package_id}/source-use-decisions"]
assert not any("publish" in path for path in ops)
status, raw = get("/api/v1/ops/kb/packages/not-present/preview")
assert status == 401 and json.loads(raw)["error"]["code"] == "AUTH_REQUIRED"
status, html = get("/")
assert status == 200
assets = re.findall(rb'(?:src|href)="(/assets/[^\"]+)"', html)
assert assets
by_path = {"/assets/" + Path(entry["destination"]).name: entry
           for entry in manifest["inputs"] if entry["destination"].startswith("web/assets/")}
for raw_asset in assets:
    asset = raw_asset.decode()
    entry = by_path[asset]
    status, content = get(asset)
    assert status == 200 and sha256(content).hexdigest() == entry.get("integrated_sha256", entry["sha256"])
print("Same-origin preview contract, anonymous denial, PG readiness and pinned assets passed")
