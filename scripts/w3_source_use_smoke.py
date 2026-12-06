"""Disposable synthetic source-use HTTP regression. PTBE_DATABASE_URL may point to isolated PG."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import secrets
import tempfile
import threading
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from ptbe.app import create_app
from ptbe.kb_staging import PackageRejected, assert_publishable
from ptbe.source_use_decisions import digest


def check(condition, label):
    assert condition, label
    checks.append(label)


checks = []
temporary = tempfile.TemporaryDirectory()
db_path = os.environ.get("PTBE_DATABASE_URL") or temporary.name + "/source-use.sqlite3"
if os.environ.get("PTBE_DATABASE_URL") and os.environ.get("PT2_W3_ISOLATED_PG") != "1":
    raise SystemExit("isolated PostgreSQL guard missing")
app = create_app(db_path)
db = app.state.database
suffix = secrets.token_hex(8)
base_id, package_id = "synthetic-base-" + suffix, "synthetic-next-" + suffix
base_digest, package_digest = secrets.token_hex(32), secrets.token_hex(32)
source = {"code": "SYNTH-S1", "identifier": "synthetic-source-v1", "license": "declared-only",
          "use_conditions": "synthetic-link", "locator": "synthetic-page"}
source_hash = digest(source)
base_manifest = {"package_id": base_id, "package_version": "synthetic-base-v1",
                 "digest_sha256": base_digest}
manifest = {"package_id": package_id, "package_version": "synthetic-candidate-v2",
            "digest_sha256": package_digest, "base_package_id": base_id,
            "base_digest_sha256": base_digest, "base_package_version": "synthetic-base-v1"}
with db.transaction() as conn:
    for pid, d, m in ((base_id, base_digest, base_manifest),
                      (package_id, package_digest, manifest)):
        conn.execute("INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)",
                     (pid, d, json.dumps(m), "candidate_unreviewed", datetime.now(timezone.utc).isoformat()))
    conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                 (package_id, "sources", 0, source["code"], json.dumps(source)))
    conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                 (package_id, "concepts", 0, "SYNTH-C1", json.dumps({
                     "domain_codes": ["engineering"], "evidence_source_codes": [source["code"]]})))
    pending_source = {**source, "code": "SYNTH-S2", "license": "unconfirmed"}
    conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                 (package_id, "sources", 1, pending_source["code"], json.dumps(pending_source)))
    conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                 (package_id, "concepts", 1, "SYNTH-C2", json.dumps({
                     "domain_codes": ["engineering"], "evidence_source_codes": [pending_source["code"]]})))

actors = {name: name + "-" + suffix for name in ("author", "reviewer", "wrong", "outsider")}
password = secrets.token_urlsafe(24)
for name, actor_id in actors.items():
    db.add_password_account(actor_id, actor_id + "@example.invalid", password)
    with db.transaction() as conn:
        conn.execute("UPDATE accounts SET email_verified_at=? WHERE actor_id=?",
                     (datetime.now(timezone.utc).isoformat(), actor_id))
db.grant_role(actors["author"], "knowledge_editor", "*")
db.grant_role(actors["reviewer"], "source_rights_reviewer", "engineering")
db.grant_role(actors["wrong"], "source_rights_reviewer", "medicine")
with db.transaction() as conn:
    conn.execute("INSERT INTO kb_package_review_sessions VALUES (?,?,?,?,?,?)",
                 (package_id, package_digest, actors["author"], json.dumps(["engineering"]),
                  "pending_professional", datetime.now(timezone.utc).isoformat()))

clients = {name: TestClient(app) for name in actors}
for name, actor_id in actors.items():
    response = clients[name].post("/api/v1/auth/login", json={
        "email": actor_id + "@example.invalid", "password": password})
    check(response.status_code == 200, "login_" + name)

base = "/api/v1/ops/kb/packages/" + package_id + "/source-use-decisions"
payload = {"expected_digest": package_digest, "expected_base_package_id": base_id,
           "expected_base_digest_sha256": base_digest,
           "expected_base_package_version": "synthetic-base-v1",
           "source_code": source["code"], "expected_source_record_sha256": source_hash,
           "source_version_ref": source["identifier"], "use_code": "link", "decision": "allow",
           "authority_evidence_refs": [{"authority_ref": "synthetic-authority-record",
                                        "locator": "synthetic-authority-page",
                                        "source_locator": "synthetic-page", "use_code": "link",
                                        "source_version_ref": source["identifier"]}],
           "reason": "合成逐用途决定", "expected_current_decision_id": None}


def send(name, body=payload, key="root", csrf=True):
    headers = {"Idempotency-Key": key}
    if csrf:
        headers["X-CSRF-Token"] = clients[name].cookies.get("pt_csrf")
    return clients[name].post(base, json=body, headers=headers)


check(send("reviewer", csrf=False).status_code == 403, "csrf_required")
with TestClient(app) as bearer_client:
    check(bearer_client.post(base, json=payload, headers={
        "Authorization": "Bearer synthetic", "Idempotency-Key": "bearer"}).status_code == 401,
          "default_bearer_denied")
check(send("wrong").status_code == 404, "wrong_domain_hidden")
check(send("outsider").status_code == 404, "outsider_hidden")
check(send("author").status_code == 403, "author_abstains")
check(send("reviewer", {**payload, "expected_digest": "0" * 64}, "bad-digest").status_code == 409,
      "digest_conflict")
check(send("reviewer", {**payload, "expected_source_record_sha256": "0" * 64}, "bad-source").status_code == 409,
      "source_conflict")
check(send("reviewer", {**payload, "expected_base_digest_sha256": "0" * 64}, "bad-base").status_code == 409,
      "baseline_conflict")
check(send("reviewer", {**payload, "authority_evidence_refs": [
    {**payload["authority_evidence_refs"][0], "use_code": "export"}]}, "bad-evidence").status_code == 422,
      "evidence_use_mismatch")
check(send("reviewer", {**payload, "authority_evidence_refs": [
    {**payload["authority_evidence_refs"][0], "source_locator": "wrong"}]},
    "bad-locator").status_code == 422, "source_locator_mismatch")
check(send("reviewer", {**payload, "expected_current_decision_id": "nonexistent"}, "bad-head").status_code == 409,
      "predecessor_conflict")
pending_payload = {**payload, "source_code": pending_source["code"],
                   "expected_source_record_sha256": digest(pending_source)}
check(send("reviewer", pending_payload, "pending-license").status_code == 409,
      "unconfirmed_license_cannot_allow")
root = send("reviewer")
check(root.status_code == 201 and root.json()["publishable"] is False, "root_created")
check(send("reviewer").json() == root.json(), "same_key_replay")
check(send("reviewer", {**payload, "reason": "different"}).status_code == 409,
      "same_key_different_body")
check(send("reviewer", key="other-root").status_code == 409, "duplicate_root_rejected")
next_payload = {**payload, "decision": "revoke", "reason": "合成撤销",
                "expected_current_decision_id": root.json()["decision_id"]}
continued = send("reviewer", next_payload, "continuation")
check(continued.status_code == 201 and continued.json()["supersedes_decision_id"] == root.json()["decision_id"],
      "continuation_created")
check(send("reviewer", next_payload, "continuation").json() == continued.json(), "continuation_replay")
check(send("reviewer", next_payload, "stale-continuation").status_code == 409, "stale_predecessor")
with db.connection() as conn:
    count = lambda table: conn.execute("SELECT count(*) AS n FROM " + table).fetchone()["n"]
    check(count("kb_source_use_decisions") == 2 and conn.execute(
        "SELECT count(*) AS n FROM audit WHERE action='kb.source_use.decide'").fetchone()["n"] == 2,
          "decision_audit_atomic_count")
    check(count("concepts") == 0 and count("relations") == 0 and count("sources") == 0,
          "public_tables_unchanged")
with db.transaction() as conn:
    if db.postgres:
        conn.execute("CREATE FUNCTION synthetic_audit_failure() RETURNS trigger LANGUAGE plpgsql AS $$ "
                     "BEGIN IF NEW.action='kb.source_use.decide' AND NEW.result='deny' "
                     "THEN RAISE EXCEPTION 'synthetic audit failure'; END IF; RETURN NEW; END $$")
        conn.execute("CREATE TRIGGER synthetic_audit_failure BEFORE INSERT ON audit "
                     "FOR EACH ROW EXECUTE FUNCTION synthetic_audit_failure()")
    else:
        conn.execute("CREATE TRIGGER synthetic_audit_failure BEFORE INSERT ON audit "
                     "WHEN NEW.action='kb.source_use.decide' AND NEW.result='deny' "
                     "BEGIN SELECT RAISE(ABORT, 'synthetic audit failure'); END")
denied = {**payload, "use_code": "export", "decision": "deny",
          "authority_evidence_refs": [{**payload["authority_evidence_refs"][0], "use_code": "export"}]}
failed = False
try:
    send("reviewer", denied, "audit-failure")
except Exception:
    failed = True
check(failed, "audit_fault_injected")
with db.connection() as conn:
    check(conn.execute("SELECT count(*) AS n FROM kb_source_use_decisions").fetchone()["n"] == 2 and
          conn.execute("SELECT count(*) AS n FROM idempotency WHERE action='kb.source_use.decide'").fetchone()["n"] == 2,
          "audit_failure_rolls_back_decision")
with db.transaction() as conn:
    conn.execute("DROP TRIGGER synthetic_audit_failure" + (" ON audit" if db.postgres else ""))
    if db.postgres:
        conn.execute("DROP FUNCTION synthetic_audit_failure()")

barrier = threading.Barrier(2)
race_payload = {**payload, "decision": "deny",
                "expected_current_decision_id": continued.json()["decision_id"]}


def race(index):
    with TestClient(app) as concurrent_client:
        for cookie in ("pt_session", "pt_csrf"):
            concurrent_client.cookies.set(cookie, clients["reviewer"].cookies.get(cookie))
        barrier.wait(timeout=5)
        return concurrent_client.post(base, json={**race_payload, "reason": "并发决定 " + str(index)},
                                      headers={"Idempotency-Key": "race-" + str(index),
                                               "X-CSRF-Token": clients["reviewer"].cookies.get("pt_csrf")})


with ThreadPoolExecutor(max_workers=2) as pool:
    raced = list(pool.map(race, (1, 2)))
check(sorted(response.status_code for response in raced) == [201, 409], "concurrent_cas_one_winner")
with db.connection() as conn:
    check(conn.execute("SELECT count(*) AS n FROM kb_source_use_decisions WHERE supersedes_decision_id=?",
                       (continued.json()["decision_id"],)).fetchone()["n"] == 1 and
          conn.execute("SELECT count(*) AS n FROM audit WHERE action='kb.source_use.decide'").fetchone()["n"] == 3,
          "concurrent_chain_single_append_and_audit")
try:
    assert_publishable(db, package_id)
    raise AssertionError("publish unexpectedly allowed")
except PackageRejected as exc:
    check(str(exc) == "server_package_reviews_missing_publication_blocked", "publish_hard_stop")
with db.transaction() as conn:
    conn.execute("DELETE FROM role_grants WHERE actor_id=? AND role='source_rights_reviewer'",
                 (actors["reviewer"],))
check(send("reviewer", next_payload, "continuation").status_code == 404,
      "replay_after_role_revocation_hidden")
db.grant_role(actors["reviewer"], "source_rights_reviewer", "engineering")
with db.transaction() as conn:
    conn.execute("UPDATE actors SET auth_epoch=auth_epoch+1 WHERE id=?", (actors["reviewer"],))
check(send("reviewer", next_payload, "continuation").status_code == 401, "replay_after_revocation_denied")
for client in clients.values():
    client.close()
temporary.cleanup()
print(json.dumps({"engine": "postgresql" if db.postgres else "sqlite", "checks": len(checks),
                  "result": "passed", "public_writes": 0}, sort_keys=True))
