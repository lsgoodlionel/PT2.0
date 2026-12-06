"""Exercise candidate review API on a disposable PostgreSQL Compose project.

Run with: docker compose --env-file .env.smoke exec -T -e PT2_PG_OPS_SMOKE=1 api python - < scripts/pg_ops_smoke.py
All identities and package rows are synthetic and remain in the disposable volume.
"""

import json
import os
import secrets
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from api.entrypoint import app


if os.environ.get("PT2_PG_OPS_SMOKE") != "1" or not app.state.database.postgres:
    raise SystemExit("PostgreSQL disposable smoke guard not satisfied")

db = app.state.database
suffix = secrets.token_hex(8)
package_id = "synthetic-ops-" + suffix
digest = secrets.token_hex(32)
actors = {role: role + "-" + suffix for role in ("author", "expert", "admin", "outsider")}
password = secrets.token_urlsafe(24)

with db.transaction() as conn:
    conn.execute("INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)",
                 (package_id, digest, "{}", "candidate_unreviewed",
                  datetime.now(timezone.utc).isoformat()))
    conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                 (package_id, "concepts", 1, "synthetic-car",
                  json.dumps({"domain_codes": ["engineering"]})))

for role, actor_id in actors.items():
    db.add_password_account(actor_id, actor_id + "@example.invalid", password,
                            3 if role == "expert" else 1)
    with db.transaction() as conn:
        conn.execute("UPDATE accounts SET email_verified_at=? WHERE actor_id=?",
                     (datetime.now(timezone.utc).isoformat(), actor_id))
db.grant_role(actors["author"], "knowledge_editor", "*")
db.grant_role(actors["expert"], "professional_reviewer", "engineering")
db.grant_qualification(actors["expert"], "engineering", 3)
db.grant_role(actors["admin"], "knowledge_admin", "*")

clients = {role: TestClient(app) for role in actors}
base = "/api/v1/ops/kb/packages/" + package_id
assert clients["outsider"].get(base).status_code == 401
for role, actor_id in actors.items():
    response = clients[role].post("/api/v1/auth/login", json={
        "email": actor_id + "@example.invalid", "password": password})
    assert response.status_code == 200, (role, response.status_code)
assert clients["outsider"].get(base).status_code == 404
assert clients["outsider"].get("/api/v1/ops/kb/packages").json()["items"] == []
assert clients["author"].get(base).json()["state"] == "candidate_unreviewed"
assert clients["author"].post(base + "/begin-review",
                              json={"expected_digest": digest}).status_code == 403

def csrf(role):
    return {"X-CSRF-Token": clients[role].cookies.get("pt_csrf")}

assert clients["author"].post(base + "/begin-review", headers=csrf("author"),
                              json={"expected_digest": "0" * 64}).status_code == 409
started = clients["author"].post(base + "/begin-review", headers=csrf("author"),
                                 json={"expected_digest": digest})
assert started.status_code == 200 and started.json()["state"] == "pending_professional"
payload = {"expected_digest": digest, "decision": "approve", "reason": "合成核验",
           "evidence_refs": ["synthetic-evidence"]}
assert clients["admin"].post(base + "/admin-decision", headers=csrf("admin"),
                             json=payload).status_code == 409
professional = clients["expert"].post(base + "/professional-decisions", headers=csrf("expert"),
                                      json={**payload, "domain_code": "engineering"})
assert professional.status_code == 200 and professional.json()["state"] == "pending_admin"
approved = clients["admin"].post(base + "/admin-decision", headers=csrf("admin"), json=payload)
assert approved.status_code == 200 and approved.json()["state"] == "approved_internal"
assert approved.json()["publications"] == 0
again = clients["admin"].post(base + "/admin-decision", headers=csrf("admin"), json=payload)
assert again.status_code == 200 and again.json() == approved.json()
with db.connection() as conn:
    assert conn.execute("SELECT count(*) AS n FROM audit WHERE target_id=? AND action LIKE ?",
                        (package_id, "kb.review.%")).fetchone()["n"] == 3
    assert conn.execute("SELECT count(*) AS n FROM concepts").fetchone()["n"] == 0
    versions = {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}
    assert versions == {"001_initial", "002_concept_type", "003_kb_staging",
                        "004_kb_package_reviews", "005_email_activation",
                        "006_authorized_export"}
with db.transaction() as conn:
    conn.execute("UPDATE kb_staging_packages SET digest_sha256=? WHERE package_id=?",
                 ("0" * 64, package_id))
assert clients["admin"].get(base).json()["state"] == "review_invalid"
assert clients["admin"].post(base + "/admin-decision", headers=csrf("admin"),
                             json=payload).status_code == 409
for client in clients.values():
    client.close()
print("Disposable PostgreSQL ops API and internal review smoke passed; publication count zero")
