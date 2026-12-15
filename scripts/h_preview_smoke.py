"""Post-integration, read-only same-origin preview contract smoke."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import urllib.error
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
frontend = json.loads((ROOT / "docs/k3-default-web-assets.json").read_text())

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
assert ready["migration_state"] == "001-018_verified"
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
assert sha256(html).hexdigest() == frontend["files"]["web/index.html"]
assets = {ref.decode() for ref in re.findall(rb'(?:src|href)="(/assets/[^"]+)"', html)}
assert assets == set(frontend["html_references"])
for asset in sorted(assets):
    status, content = get(asset)
    assert status == 200 and sha256(content).hexdigest() == frontend["files"]["web" + asset], asset
print("Same-origin preview contract, anonymous denial, PG readiness and pinned assets passed")
