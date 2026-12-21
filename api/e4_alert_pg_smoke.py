"""Synthetic login and alert setting smoke against the isolated live PG API."""
import http.cookiejar
import json
import os
import secrets
import urllib.request
from datetime import datetime, timedelta, timezone

from ptbe.db import Database
from ptbe.domain import now
from api.e4_alert_isolation import isolated_alert_project


def main():
    if not isolated_alert_project(os.environ.get("APP_ENV"), os.environ.get("PT2_PROJECT_NAME", "")):
        raise SystemExit("isolated smoke only")
    actor_id = "e4-alert-" + secrets.token_hex(8)
    email = actor_id + "@example.invalid"
    password = secrets.token_urlsafe(24)
    database = Database(os.environ["PTBE_DATABASE_URL"], mode="runtime")
    database.add_password_account(actor_id, email, password, 1)
    with database.transaction() as conn:
        conn.execute("UPDATE accounts SET email_verified_at=? WHERE actor_id=?", (now(), actor_id))
        expiry = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        conn.execute("INSERT INTO role_grants(actor_id,role,domain_code,expires_at) VALUES (?,?,?,?)",
                     (actor_id, "mail_admin", "*", expiry))

    base = "http://127.0.0.1:8000"
    jar = http.cookiejar.CookieJar()
    client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def request(path, method="GET", body=None, headers=None):
        payload = json.dumps(body).encode() if body is not None else None
        request_headers = dict(headers or {})
        if payload is not None:
            request_headers["Content-Type"] = "application/json"
        if method != "GET":
            request_headers["Origin"] = base
        req = urllib.request.Request(base + path, data=payload, headers=request_headers, method=method)
        with client.open(req, timeout=5) as response:
            assert response.headers.get("Cache-Control") == "no-store"
            return response.status, json.load(response)

    login = request("/api/v1/auth/login", "POST", {"email": email, "password": password})
    assert login[0] == 200
    csrf = next(cookie.value for cookie in jar if cookie.name == "pt_csrf")
    settings = request("/api/v1/ops/admin-alerts/settings")
    assert settings[0] == 200
    saved = request("/api/v1/ops/admin-alerts/settings", "PUT",
                    {"expected_revision": settings[1]["revision"],
                     "recipient": "admin@example.invalid", "enabled": True},
                    {"X-CSRF-Token": csrf, "Idempotency-Key": secrets.token_hex(16)})
    assert saved[0] == 200 and saved[1]["enabled"]
    print(json.dumps({"login": login[0], "settings": settings[0], "save": saved[0],
                      "role": "synthetic_mail_admin", "transport": "separate_smtp_sink"}))


if __name__ == "__main__":
    main()
