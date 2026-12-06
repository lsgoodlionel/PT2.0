"""Disposable Nginx/PG smoke; synthetic fixture only, no credential output."""
import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen

assert os.environ.get("PTBE_R02_DISPOSABLE") == "1"
base = os.environ["PTBE_R02_WEB_URL"].rstrip("/")


def call(path, method="GET", body=None, headers=None):
    request = Request(base + path, method=method,
                      data=json.dumps(body).encode() if body is not None else None,
                      headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urlopen(request, timeout=8) as response:
            return response.status, json.loads(response.read()), dict(response.headers)
    except HTTPError as exc:
        return exc.code, json.loads(exc.read()), dict(exc.headers)


ready = call("/api/v1/readiness")
assert ready[0] == 503 and ready[1]["migration_state"] == "unverified"
assert ready[2].get("cache-control") == "no-store"
assert call("/api/v1/health")[0] == 200
assert call("/api/v1/me", headers={"Cookie": "pt_session=admin-session"})[0] == 200
login = call("/api/v1/auth/login", "POST",
             {"email": "nonexistent@example.invalid", "password": "synthetic-no-match"},
             {"Origin": base})
assert login[0] == 401 and login[1]["error"]["code"] == "INVALID_CREDENTIALS"
reader = {"Cookie": "pt_session=reviewer-session"}
current = call("/api/v1/ops/kb/packages/G01-SYN/sources/SYN-S1/uses/public_display/eligibility",
               headers=reader)
old = call("/api/v1/ops/kb/packages/LEGACY-PKG/sources/SYN-S1/uses/public_display/eligibility",
           headers=reader)
assert current[0] == old[0] == 200
assert current[1]["allowed"] is False and old[1]["allowed"] is False
assert current[1]["publishable"] is False and old[1]["publishable"] is False
assert current[2].get("cache-control") == old[2].get("cache-control") == "no-store"
path = "/api/v1/ops/kb/source-reviewer-grants"
body = {"target_actor_id": "author", "domain_code": "domain-a", "action": "grant",
        "authority_ref": "r02-synthetic", "reason": "synthetic readiness smoke"}
headers = {"Cookie": "pt_session=admin-session; pt_csrf=csrf",
           "X-CSRF-Token": "csrf", "Idempotency-Key": "r02-http-grant"}
cross = call(path, "POST", body, {**headers, "Origin": "https://invalid.example"})
assert cross[0] == 403
same = call(path, "POST", body, {**headers, "Origin": base})
assert same[0] == 200 and same[1]["publishable"] is False
print(json.dumps({"readiness": 503, "health": 200, "me": 200,
                  "login_unknown": 401, "g01_read": current[0], "legacy_012_read": old[0],
                  "g01_cross_origin": cross[0], "g01_same_origin": same[0],
                  "public_release": False, "no_store": True}, sort_keys=True))
