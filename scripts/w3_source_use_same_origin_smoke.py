"""Exercise synthetic source-use decisions over the disposable Nginx entry."""

import argparse
import hashlib
import http.cookiejar
import json
import subprocess
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from ci_isolation import is_ci_project


PROVISION = r'''
import json, os, secrets
from ptbe.db import Database
from ptbe.domain import now
from ptbe.source_use_decisions import digest

db = Database(os.environ["PTBE_DATABASE_URL"])
suffix = secrets.token_hex(8)
package_id, base_id = "w3-http-package-" + suffix, "w3-http-base-" + suffix
package_digest, base_digest = secrets.token_hex(32), secrets.token_hex(32)
author, reviewer = "w3-http-author-" + suffix, "w3-http-reviewer-" + suffix
password = secrets.token_urlsafe(24)
for actor in (author, reviewer):
    db.add_password_account(actor, actor + "@example.invalid", password)
    with db.transaction() as conn:
        conn.execute("UPDATE accounts SET email_verified_at=? WHERE actor_id=?", (now(), actor))
db.grant_role(author, "knowledge_editor", "*")
db.grant_role(reviewer, "source_rights_reviewer", "engineering")
source = {"code":"W3-SYNTH-S1", "identifier":"synthetic-source-v1",
          "license":"declared-only", "use_conditions":"synthetic-link",
          "locator":"synthetic-page"}
manifest = {"package_id":package_id, "package_version":"synthetic-candidate-v2",
            "digest_sha256":package_digest, "base_package_id":base_id,
            "base_digest_sha256":base_digest, "base_package_version":"synthetic-base-v1"}
base_manifest = {"package_id":base_id, "package_version":"synthetic-base-v1",
                 "digest_sha256":base_digest}
with db.transaction() as conn:
    for pid, d, m in ((base_id,base_digest,base_manifest), (package_id,package_digest,manifest)):
        conn.execute("INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)",
                     (pid,d,json.dumps(m),"candidate_unreviewed",now()))
    conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                 (package_id,"sources",0,source["code"],json.dumps(source)))
    conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                 (package_id,"concepts",0,"W3-SYNTH-C1",json.dumps({
                     "domain_codes":["engineering"],"evidence_source_codes":[source["code"]]})))
    conn.execute("INSERT INTO kb_package_review_sessions VALUES (?,?,?,?,?,?)",
                 (package_id,package_digest,author,json.dumps(["engineering"]),
                  "pending_professional",now()))
    public_before = conn.execute("SELECT count(*) AS n FROM concepts").fetchone()["n"]
print(json.dumps({"package_id":package_id,"package_digest":package_digest,
                  "base_id":base_id,"base_digest":base_digest,"source_hash":digest(source),
                  "source":source,"reviewer_email":reviewer+"@example.invalid",
                  "password":password,"public_before":public_before}))
'''

VERIFY = r'''
import json, os
from ptbe.db import Database
from ptbe.kb_staging import PackageRejected, assert_publishable

db = Database(os.environ["PTBE_DATABASE_URL"])
package_id = os.environ["PT2_SYNTH_PACKAGE_ID"]
with db.connection() as conn:
    decisions = conn.execute("SELECT decision,supersedes_decision_id FROM kb_source_use_decisions "
                             "WHERE package_id=? ORDER BY decided_at,id", (package_id,)).fetchall()
    audit = conn.execute("SELECT count(*) AS n FROM audit WHERE action='kb.source_use.decide' "
                         "AND target_id IN (SELECT id FROM kb_source_use_decisions WHERE package_id=?)",
                         (package_id,)).fetchone()["n"]
    public = conn.execute("SELECT count(*) AS n FROM concepts").fetchone()["n"]
    expected_public = json.loads(os.environ["PT2_SYNTH_PUBLIC_BEFORE"])
    assert len(decisions)==2 and {row["decision"] for row in decisions}=={"allow","revoke"}
    assert audit==2 and public==expected_public
try:
    assert_publishable(db,package_id)
except PackageRejected as exc:
    assert str(exc)=="server_package_reviews_missing_publication_blocked"
else:
    raise AssertionError("publication unexpectedly allowed")
print("source-use decisions audited; public table unchanged; publication blocked")
'''

SNAPSHOT = r'''
import hashlib, json, os
from ptbe.db import Database

db = Database(os.environ["PTBE_DATABASE_URL"])
with db.connection() as conn:
    tables = [row["table_name"] for row in conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY table_name")]
    fingerprints = {}
    for table in tables:
        rows = [json.dumps(dict(row), sort_keys=True, default=str, ensure_ascii=False)
                for row in conn.execute('SELECT * FROM "' + table + '"')]
        fingerprints[table] = {"count": len(rows), "sha256": hashlib.sha256(
            json.dumps(sorted(rows), ensure_ascii=False).encode()).hexdigest()}
print(json.dumps(fingerprints, sort_keys=True))
'''

parser = argparse.ArgumentParser()
parser.add_argument("--base", default="http://127.0.0.1:18081")
parser.add_argument("--env-file")
args = parser.parse_args()
base = args.base.rstrip("/")
compose = ["docker", "compose"] + (["--env-file", args.env_file] if args.env_file else [])
config = json.loads(subprocess.check_output(compose + ["config", "--format", "json"], text=True))
assert is_ci_project(config)
seed = json.loads(subprocess.run(compose + ["exec", "-T", "api", "python", "-"],
                                 input=PROVISION, text=True, capture_output=True, check=True).stdout)

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def request(path, method="GET", payload=None, headers=None, client=opener):
    body = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(base + path, data=body, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with client.open(req, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


route = "/api/v1/ops/kb/packages/" + seed["package_id"] + "/source-use-decisions"
source = seed["source"]
payload = {"expected_digest": seed["package_digest"],
           "expected_base_package_id": seed["base_id"],
           "expected_base_digest_sha256": seed["base_digest"],
           "expected_base_package_version": "synthetic-base-v1",
           "source_code": source["code"],
           "expected_source_record_sha256": seed["source_hash"],
           "source_version_ref": source["identifier"], "use_code": "link",
           "decision": "allow", "authority_evidence_refs": [{
               "authority_ref": "synthetic-authority-record", "locator": "synthetic-authority-page",
               "source_locator": source["locator"], "use_code": "link",
               "source_version_ref": source["identifier"]}],
           "reason": "合成逐用途决定", "expected_current_decision_id": None}
assert request(route, "POST", payload)[0] == 401
assert request("/api/v1/auth/login", "POST", {
    "email": seed["reviewer_email"], "password": seed["password"]},
    {"Origin": base, "Sec-Fetch-Site": "same-origin"})[0] == 200
csrf = next(cookie.value for cookie in jar if cookie.name == "pt_csrf")
headers = {"Origin": base, "Sec-Fetch-Site": "same-origin", "X-CSRF-Token": csrf,
           "Idempotency-Key": "root"}


def snapshot():
    result = subprocess.run(compose + ["exec", "-T", "api", "python", "-"],
                            input=SNAPSHOT, text=True, capture_output=True, check=True)
    return json.loads(result.stdout)


def deny(label, request_headers):
    before = snapshot()
    status, body = request(route, "POST", payload, request_headers)
    after = snapshot()
    assert status == 403 and body["error"]["code"] == "CSRF_REQUIRED", (label, status, body)
    assert before == after, (label, "database changed")
    print(json.dumps({"case": label, "status": status, "error": body["error"]["code"],
                      "before_sha256": hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest(),
                      "after_sha256": hashlib.sha256(json.dumps(after, sort_keys=True).encode()).hexdigest()},
                     sort_keys=True))


deny("csrf_missing", {k: v for k, v in headers.items() if k != "X-CSRF-Token"})
deny("csrf_mismatch", {**headers, "X-CSRF-Token": "wrong"})
deny("origin_other_host", {**headers, "Origin": "https://outside.example.invalid"})
parsed_base = urlsplit(base)
deny("origin_other_port", {**headers, "Origin": f"{parsed_base.scheme}://{parsed_base.hostname}:{parsed_base.port + 1}"})
deny("origin_other_scheme", {**headers, "Origin": base.replace("http://", "https://", 1)})
deny("fetch_cross_site_with_origin", {**headers, "Sec-Fetch-Site": "cross-site"})
deny("fetch_cross_site_without_origin", {k: v for k, v in
     {**headers, "Sec-Fetch-Site": "cross-site"}.items() if k != "Origin"})

before_success = snapshot()
status, first = request(route, "POST", payload, headers)
assert status == 201 and first["publishable"] is False
after_success = snapshot()
assert after_success["kb_source_use_decisions"]["count"] == before_success["kb_source_use_decisions"]["count"] + 1
assert after_success["audit"]["count"] == before_success["audit"]["count"] + 1
assert after_success["idempotency"]["count"] == before_success["idempotency"]["count"] + 1
for table in before_success:
    if table not in ("kb_source_use_decisions", "audit", "idempotency"):
        assert before_success[table] == after_success[table], table
status, repeated = request(route, "POST", payload, headers)
assert status == 201 and repeated == first
assert request(route, "POST", {**payload, "expected_digest": "0" * 64},
               {**headers, "Idempotency-Key": "wrong-digest"})[0] == 409
revoked = {**payload, "decision": "revoke", "reason": "合成撤权",
           "expected_current_decision_id": first["decision_id"]}
status, second = request(route, "POST", revoked, {**headers, "Idempotency-Key": "revoke"})
assert status == 201 and second["supersedes_decision_id"] == first["decision_id"]
verification = subprocess.run(compose + ["exec", "-T", "-e",
    "PT2_SYNTH_PUBLIC_BEFORE=" + json.dumps(seed["public_before"]), "-e",
    "PT2_SYNTH_PACKAGE_ID=" + seed["package_id"], "api", "python", "-"],
    input=VERIFY,
    text=True, capture_output=True, check=True)
assert "publication blocked" in verification.stdout
print("Same-origin source-use login, CSRF, Origin, CAS, replay, revoke, audit and zero public writes passed")
