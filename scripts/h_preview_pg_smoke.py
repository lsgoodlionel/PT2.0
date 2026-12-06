"""Post-integration preview authorization and zero-write smoke on disposable PG.

Run only after the fixed BE/FE inputs are accepted and copied into this candidate:
docker compose --env-file .env.smoke exec -T -e PT2_H_PREVIEW_SMOKE=1 api python - < scripts/h_preview_pg_smoke.py
"""

import json
import os
import secrets
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from api.entrypoint import app


if os.environ.get("PT2_H_PREVIEW_SMOKE") != "1" or not app.state.database.postgres:
    raise SystemExit("Disposable PostgreSQL preview smoke guard not satisfied")

db = app.state.database
suffix = secrets.token_hex(8)
candidate_id = "preview-candidate-" + suffix
baseline_id = "preview-baseline-" + suffix
digest = secrets.token_hex(32)
password = secrets.token_urlsafe(24)
actors = {role: role + "-" + suffix for role in ("editor", "admin", "expert", "outsider")}


def stage(package_id, package_version, base_version=None, with_records=False):
    manifest = {"package_version": package_version, "base_package_version": base_version,
                "digest_sha256": digest, "policy_version": "unapproved",
                "review_decision_refs": []}
    with db.transaction() as conn:
        conn.execute("INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)",
                     (package_id, digest, json.dumps(manifest), "candidate_unreviewed",
                      datetime.now(timezone.utc).isoformat()))
        if with_records:
            conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                         (package_id, "concepts", 1, "synthetic-concept",
                          json.dumps({"code": "synthetic-concept", "domain_codes": ["engineering"]})))
            conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                         (package_id, "sources", 1, "synthetic-source",
                          json.dumps({"code": "synthetic-source", "license": "unconfirmed",
                                      "use_conditions": "unconfirmed", "verification_status": "candidate"})))
            conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                         (package_id, "sources", 2, "synthetic-declared-source",
                          json.dumps({"code": "synthetic-declared-source",
                                      "license": "CC BY 4.0", "use_conditions": "summary_only",
                                      "verification_status": "verified"})))


stage(candidate_id, "0.3.0-candidate", "0.2.0-candidate", with_records=True)
for role, actor_id in actors.items():
    db.add_password_account(actor_id, actor_id + "@example.invalid", password,
                            3 if role == "expert" else 1)
    with db.transaction() as conn:
        conn.execute("UPDATE accounts SET email_verified_at=? WHERE actor_id=?",
                     (datetime.now(timezone.utc).isoformat(), actor_id))
db.grant_role(actors["editor"], "knowledge_editor", "*")
db.grant_role(actors["admin"], "knowledge_admin", "*")
db.grant_role(actors["expert"], "professional_reviewer", "engineering")
db.grant_qualification(actors["expert"], "engineering", 3)

clients = {role: TestClient(app) for role in actors}
path = "/api/v1/ops/kb/packages/" + candidate_id + "/preview"
assert clients["outsider"].get(path).status_code == 401
for role, actor_id in actors.items():
    response = clients[role].post("/api/v1/auth/login", json={
        "email": actor_id + "@example.invalid", "password": password})
    assert response.status_code == 200, (role, response.status_code)

with db.connection() as conn:
    before = tuple(conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
                   for table in ("concepts", "categories", "relations", "kb_staging_records",
                                 "kb_package_review_decisions"))
assert clients["outsider"].get(path).status_code == 404
assert clients["expert"].get(path).status_code == 404
for role in ("editor", "admin"):
    response = clients[role].get(path)
    assert response.status_code == 200, (role, response.status_code)
    view = response.json()
    assert view["can_compare"] is False and view["publishable"] is False
    assert "baseline_missing" in view["version_conflicts"]
    assert any(item.startswith("source_license_unconfirmed") for item in view["data_gaps"])
    assessments = {item["source_code"]: item for item in view["source_license_assessments"]}
    assert assessments["synthetic-source"]["status"] == "unresolved"
    assert assessments["synthetic-declared-source"]["status"] == "declared_unverified"
    assert "source_license_evidence_unverified:synthetic-declared-source" in view["data_gaps"]

stage(baseline_id, "0.2.0-candidate")
response = clients["editor"].get(path)
assert response.status_code == 200
view = response.json()
assert view["can_compare"] is True and view["publishable"] is False
assert view["baseline_package_id"] == baseline_id
assert "synthetic-concept" in view["changes"]["concepts"]["added"]
assert "baseline_lineage_unverified" in view["data_gaps"]
with db.connection() as conn:
    after = tuple(conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
                  for table in ("concepts", "categories", "relations", "kb_staging_records",
                                "kb_package_review_decisions"))
assert before[0:3] == after[0:3] == (0, 0, 0)
assert after[3] == before[3] and after[4] == before[4] == 0
for client in clients.values():
    client.close()
print("Disposable PG preview roles, comparison, license states and zero public writes passed")
