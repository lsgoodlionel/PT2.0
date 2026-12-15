"""Same-origin H01 invitation and activation on a disposable Compose project."""

import argparse
from hashlib import sha256
import http.cookiejar
import json
from pathlib import Path
import secrets
import subprocess
import urllib.error
import urllib.request

from ci_isolation import is_ci_project


parser = argparse.ArgumentParser()
parser.add_argument("--env-file")
parser.add_argument("--base", required=True)
args = parser.parse_args()
base = args.base.rstrip("/")
manifest = json.loads((Path(__file__).resolve().parents[1] / "h01-inputs.json").read_text())
for entry in manifest["fe_page_allowlist"]:
    path = "/" + entry["destination"].removeprefix("web/")
    if path == "/h01/index.html":
        path = "/h01/"
    with urllib.request.urlopen(base + path, timeout=5) as response:
        assert response.status == 200
        assert sha256(response.read()).hexdigest() == entry["sha256"]
compose = ["docker", "compose"] + (["--env-file", args.env_file] if args.env_file else [])
config = json.loads(subprocess.check_output(compose + ["config", "--format", "json"], text=True))
if not is_ci_project(config):
    raise SystemExit("Refusing activation test outside a disposable Compose project")

email = "h01-" + secrets.token_hex(8) + "@example.invalid"
password = secrets.token_urlsafe(24)
subprocess.run(compose + ["exec", "-T", "api", "python", "-m", "ptbe.manage",
                          "invite-account", "--email", email],
               capture_output=True, text=True, check=True)
capture = subprocess.run(
    compose + ["exec", "-T", "api", "python", "-"],
    input="import json\nprint(json.dumps(json.loads(open('/data/activation.ndjson').read().splitlines()[-1])))\n",
    capture_output=True, text=True, check=True,
)
record = json.loads(capture.stdout)
assert record["email"] == email
challenge = record["challenge"]

jar = http.cookiejar.CookieJar()
client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def request(path, payload=None, origin=base, headers=None):
    body = json.dumps(payload).encode() if payload is not None else None
    request_headers = {"Content-Type": "application/json", "Origin": origin}
    request_headers.update(headers or {})
    req = urllib.request.Request(base + path, data=body, headers=request_headers,
                                 method="POST" if body is not None else "GET")
    try:
        with client.open(req, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


login = {"email": email, "password": password}
assert request("/api/v1/auth/login", login)[0] == 401
assert request("/api/v1/auth/activate",
               {"email": email, "challenge": challenge, "password": password},
               origin=base.replace("http://", "https://", 1))[0] == 403
assert request("/api/v1/auth/activate",
               {"email": email, "challenge": challenge, "password": password})[0] == 200
assert request("/api/v1/auth/activate",
               {"email": email, "challenge": challenge, "password": password})[0] == 401
assert request("/api/v1/auth/resend-activation", {"email": "unknown@example.invalid"})[0] == 202
assert request("/api/v1/auth/resend-activation", {"email": email})[0] == 202
assert request("/api/v1/auth/login", login, origin=base + "/unexpected")[0] == 403
assert request("/api/v1/auth/login", login)[0] == 200
assert request("/api/v1/me")[0] == 200
csrf = next(cookie.value for cookie in jar if cookie.name == "pt_csrf")
assert request("/api/v1/auth/logout", {}, headers={"X-CSRF-Token": csrf})[0] == 200
assert request("/api/v1/me")[0] == 401
print("Disposable PG H01 invitation, activation, origin, one-use and logout passed")
