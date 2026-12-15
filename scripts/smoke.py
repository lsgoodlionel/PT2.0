"""Small repeatable Compose smoke check for ENG and QA."""

import argparse
import json
import re
import time
import urllib.error
import urllib.request


parser = argparse.ArgumentParser()
parser.add_argument("--base", default="http://127.0.0.1:18081")
args = parser.parse_args()
base = args.base.rstrip("/")


def get(path):
    try:
        with urllib.request.urlopen(base + path, timeout=3) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


for attempt in range(30):
    try:
        status, headers, body = get("/api/v1/readiness")
        if status == 200 and json.loads(body)["status"] == "ready":
            break
    except (OSError, ValueError, KeyError):
        pass
    time.sleep(1)
else:
    raise SystemExit("Active business store did not become ready")

status, headers, body = get("/")
assert status == 200 and "zh-CN" in body.decode("utf-8")
assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', body.decode("utf-8"))
assert assets, "Real Web build assets not referenced"
for asset in assets:
    status, _headers, asset_body = get(asset)
    assert status == 200 and asset_body, asset
status, headers, body = get("/api/v1/health")
assert status == 200 and json.loads(body)["status"] == "ok"
status, headers, body = get("/api/v1/readiness")
readiness = json.loads(body)
assert status == 200 and readiness["storage"] == "postgresql"
assert readiness["migration_state"] == "001-018_verified"
for path in ("/api/v1/me", "/api/v1/taxonomies", "/api/v1/concepts/car"):
    status, headers, body = get(path)
    assert status == 401, (path, status)
    assert json.loads(body)["error"]["code"] == "AUTH_REQUIRED"
print("Real Web assets, API proxy, health and anonymous-denial smoke passed")
