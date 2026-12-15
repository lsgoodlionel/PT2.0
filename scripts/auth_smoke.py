"""Real login, rotation, CSRF and logout through the same-origin Compose entry.

Requires a disposable project. Credentials are randomized and kept in process memory.
"""

import argparse
import http.cookiejar
import json
import subprocess
import urllib.error
import urllib.request

from ci_isolation import is_ci_project


PROVISION = r'''
import json, os, secrets
from ptbe.db import Database
from ptbe.domain import now

db = Database(os.environ.get("PTBE_DATABASE_URL") or os.environ["PTBE_DATABASE"])
actor = "auth-smoke-" + secrets.token_hex(8)
email = "auth-smoke-" + secrets.token_hex(8) + "@example.invalid"
password = secrets.token_urlsafe(24)
db.add_password_account(actor, email, password, 1)
with db.transaction() as conn:
    conn.execute("UPDATE accounts SET email_verified_at=? WHERE actor_id=?", (now(), actor))
db.add_taxonomy("life", "生活应用", "life-root")
db.add_category("life-root", "L", "life", None, "生活应用", 0)
db.add_category("life-auto", "L.AUTO", "life", "life-root", "出行用车", 1)
db.add_published_concept("car", "general", "汽车", "隔离测试正文", summary="隔离测试摘要")
db.place_concept("car", "life-auto")
print(json.dumps({"email": email, "password": password}))
'''


parser = argparse.ArgumentParser()
parser.add_argument("--base", default="http://127.0.0.1:18081")
parser.add_argument("--env-file")
args = parser.parse_args()
base = args.base.rstrip("/")
compose = ["docker", "compose"] + (["--env-file", args.env_file] if args.env_file else [])
config = json.loads(subprocess.check_output(compose + ["config", "--format", "json"], text=True))
project = config["name"]
if not (is_ci_project(config) or project in {"pt2_auth_smoke", "pt2_pg_smoke", "pt2_qa"}):
    raise SystemExit("Refusing to create an account outside a disposable Compose project")

result = subprocess.run(
    compose + ["exec", "-T", "api", "python", "-"],
    input=PROVISION,
    capture_output=True,
    text=True,
    check=True,
)
credentials = json.loads(result.stdout)
jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def request(path, method="GET", payload=None, headers=None, client=opener):
    body = json.dumps(payload).encode() if payload is not None else None
    request_headers = {"Content-Type": "application/json"} if body is not None else {}
    request_headers.update(headers or {})
    req = urllib.request.Request(base + path, data=body, headers=request_headers, method=method)
    try:
        with client.open(req, timeout=5) as response:
            return response.status, response.headers, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, error.headers, json.loads(error.read())


assert request("/api/v1/me")[0] == 401
assert request("/api/v1/auth/login", "POST", {"email": credentials["email"], "password": "wrong-value"})[0] == 401
assert request("/api/v1/auth/login", "POST", credentials,
               headers={"Origin": "https://outside.example.invalid"})[0] == 403
assert request("/api/v1/auth/login", "POST", credentials,
               headers={"Origin": base.replace("http://", "https://", 1)})[0] == 403
assert request("/api/v1/auth/login", "POST", credentials,
               headers={"Origin": base + "/invalid"})[0] == 403
assert request("/api/v1/auth/login", "POST", credentials,
               headers={"Origin": base, "Sec-Fetch-Site": "cross-site"})[0] == 403
status, headers, body = request("/api/v1/auth/login", "POST", credentials,
                                headers={"Origin": base, "Sec-Fetch-Site": "same-origin"})
assert status == 200 and body["account"]["read_level"] == "L1"
cookies = {cookie.name: cookie for cookie in jar}
assert {"pt_session", "pt_csrf"} <= set(cookies)
set_cookies = headers.get_all("Set-Cookie", [])
assert any(header.startswith("pt_session=") and "httponly" in header.lower() and "samesite=lax" in header.lower() for header in set_cookies)
assert any(header.startswith("pt_csrf=") and "httponly" not in header.lower() for header in set_cookies)
assert headers.get("Cache-Control") == "no-store"
first_session = cookies["pt_session"].value
assert request("/api/v1/me")[0] == 200
status, _headers, response = request("/api/v1/categories/life-auto/concepts")
assert status == 200 and response["items"][0]["concept_id"] == "car"
status, _headers, _body = request("/api/v1/auth/login", "POST", credentials,
                                  headers={"Origin": base, "Sec-Fetch-Site": "same-origin"})
assert status == 200
cookies = {cookie.name: cookie for cookie in jar}
assert cookies["pt_session"].value != first_session
old_request = urllib.request.Request(base + "/api/v1/me", headers={"Cookie": "pt_session=" + first_session})
try:
    urllib.request.urlopen(old_request, timeout=5)
    raise AssertionError("Old session remained valid after rotation")
except urllib.error.HTTPError as error:
    assert error.code == 401
assert request("/api/v1/auth/logout", "POST")[0] == 403
assert request("/api/v1/auth/logout", "POST", headers={"X-CSRF-Token": "invalid"})[0] == 403
assert request("/api/v1/auth/logout", "POST", headers={"X-CSRF-Token": cookies["pt_csrf"].value})[0] == 200
assert request("/api/v1/me")[0] == 401
assert request("/api/v1/me", headers={"Authorization": "Bearer invalid"})[0] == 401
print("Same-origin real login, cookie flags, rotation, CSRF, logout and anonymous denial passed")
