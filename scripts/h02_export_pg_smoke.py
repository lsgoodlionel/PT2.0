"""Authorization-filtered JSON/CSV export on disposable PostgreSQL."""

import csv
import io
import os
import secrets

from fastapi.testclient import TestClient

from ptbe.app import create_app
from ptbe.domain import now


if (os.environ.get("PT2_H02_EXPORT_SMOKE") != "1" or
        not os.environ.get("PT2_PROJECT_NAME", "").startswith("pt2_ci_")):
    raise SystemExit("Disposable PostgreSQL export guard not satisfied")
app = create_app()
if not app.state.database.postgres:
    raise SystemExit("PostgreSQL export guard not satisfied")

db = app.state.database
with db.connection() as conn:
    assert conn.execute("SELECT count(*) AS n FROM accounts").fetchone()["n"] == 0
    assert conn.execute("SELECT count(*) AS n FROM export_jobs").fetchone()["n"] == 0

password = secrets.token_urlsafe(24)
for actor_id, level in (("reader", 1), ("expert", 3), ("other", 1)):
    db.add_password_account(actor_id, actor_id + "@example.invalid", password, level)
    with db.transaction() as conn:
        conn.execute("UPDATE accounts SET email_verified_at=? WHERE actor_id=?",
                     (now(), actor_id))
db.grant_qualification("expert", "engineering", 3)
db.add_taxonomy("life", "生活应用", "root")
db.add_category("root", "L", "life", None, "生活应用", 0)
db.add_category("auto", "L.AUTO", "life", "root", "出行", 1)
db.add_category("restricted", "L.SECRET", "life", "root", "专业材料", 2, "engineering", 3)
db.add_published_concept("car", "engineering", '=HYPERLINK("https://example.invalid")',
                         "合成专业正文", summary="合成摘要", type_code="object")
db.add_published_concept("body", "engineering", "车身", "车身正文", type_code="object")
db.add_published_concept("ore", "engineering", "矿石", "专业正文", 3, type_code="material")
db.place_concept("car", "auto")
db.place_concept("body", "auto")
db.place_concept("ore", "restricted")
db.add_source("s-good", "=SUM(1,1)")
db.add_source("s-hidden", "未获出口许可")
db.attach_source("car", "s-good")
db.attach_source("car", "s-hidden")
db.add_relation("r-body", "car", "body", "HAS_COMPONENT", "+private-scope", "s-good")
db.add_relation("r-ore", "car", "ore", "USES_MATERIAL", "专业关系", "s-good")
with db.transaction() as conn:
    for kind, resource_id, level in (
        ("concept", "car", 1), ("concept", "body", 1), ("concept", "ore", 3),
        ("source", "s-good", 1), ("relation", "r-body", 1), ("relation", "r-ore", 3),
    ):
        conn.execute("INSERT INTO export_object_grants VALUES (?,?,?,?,?,NULL)",
                     (kind, resource_id, 1, level, "engineering"))
    for kind, resource_id, field, level in (
        ("concept", "car", "title", 1), ("concept", "car", "summary", 1),
        ("concept", "car", "body", 3), ("concept", "body", "title", 1),
        ("concept", "ore", "title", 3), ("source", "s-good", "label", 1),
        ("relation", "r-body", "type_code", 1), ("relation", "r-body", "scope", 3),
        ("relation", "r-ore", "type_code", 3),
    ):
        conn.execute("INSERT INTO export_field_grants VALUES (?,?,?,?,?,?,NULL)",
                     (kind, resource_id, field, 1, level, "engineering"))

clients = {name: TestClient(app) for name in ("reader", "expert", "other")}
for name, client in clients.items():
    result = client.post("/api/v1/auth/login", json={
        "email": name + "@example.invalid", "password": password})
    assert result.status_code == 200, (name, result.status_code)


def create(name, fmt, key):
    client = clients[name]
    return client.post("/api/v1/exports", json={
        "schema_version": 1, "root_category_id": "root", "format": fmt},
        headers={"X-CSRF-Token": client.cookies.get("pt_csrf"), "Idempotency-Key": key})


anonymous = TestClient(app)
assert anonymous.post("/api/v1/exports", json={
    "schema_version": 1, "root_category_id": "root", "format": "json"}).status_code == 401
assert clients["reader"].post("/api/v1/exports", json={
    "schema_version": 1, "root_category_id": "root", "format": "json"},
    headers={"Idempotency-Key": "missing-csrf"}).status_code == 403
with db.connection() as conn:
    before = tuple(conn.execute(f"SELECT count(*) AS n FROM {name}").fetchone()["n"]
                   for name in ("concepts", "relations", "sources", "revisions"))

created = create("reader", "json", "reader-one")
assert created.status_code == 201, created.status_code
ticket = created.json()
assert (ticket["node_count"], ticket["edge_count"], ticket["source_count"]) == (2, 1, 1)
assert create("reader", "json", "reader-one").json() == ticket
assert create("reader", "csv", "reader-one").status_code == 409
assert clients["other"].get(ticket["download_path"]).status_code == 404
download = clients["reader"].get(ticket["download_path"])
assert download.status_code == 200
payload = download.json()
assert [row["id"] for row in payload["nodes"]] == ["body", "car"]
assert [row["id"] for row in payload["edges"]] == ["r-body"]
assert [row["id"] for row in payload["sources"]] == ["s-good"]
assert "body" not in next(row for row in payload["nodes"] if row["id"] == "car")["fields"]
assert "ore" not in str(payload) and "s-hidden" not in str(payload)

csv_created = create("expert", "csv", "expert-csv")
assert csv_created.status_code == 201
csv_ticket = csv_created.json()
assert (csv_ticket["node_count"], csv_ticket["edge_count"], csv_ticket["source_count"]) == (3, 2, 1)
csv_download = clients["expert"].get(csv_ticket["download_path"])
assert csv_download.status_code == 200
rows = list(csv.DictReader(io.StringIO(csv_download.content.decode("utf-8-sig"))))
assert any(row["kind"] == "node_source" and row["source_id"] == "s-good" for row in rows)
assert any(row["kind"] == "edge" and row["source_id"] == "s-good" for row in rows)
assert all(not row["value"].lstrip().startswith(("=", "+", "-", "@")) for row in rows)
with db.connection() as conn:
    after = tuple(conn.execute(f"SELECT count(*) AS n FROM {name}").fetchone()["n"]
                  for name in ("concepts", "relations", "sources", "revisions"))
assert before == after
with db.transaction() as conn:
    conn.execute("UPDATE export_object_grants SET allow_export=0 "
                 "WHERE resource_kind='concept' AND resource_id='body'")
assert clients["reader"].get(ticket["download_path"]).status_code == 404
assert create("reader", "json", "reader-one").status_code == 409
with db.transaction() as conn:
    conn.execute("UPDATE export_jobs SET expires_at='2000-01-01T00:00:00Z' WHERE id=?",
                 (csv_ticket["export_id"],))
assert clients["expert"].get(csv_ticket["download_path"]).status_code == 404
with db.transaction() as conn:
    conn.execute("UPDATE actors SET auth_epoch=auth_epoch+1 WHERE id='expert'")
assert clients["expert"].get(csv_ticket["download_path"]).status_code == 401

anonymous.close()
for client in clients.values():
    client.close()
print("Disposable PG H02 JSON/CSV authorization, revocation, expiry and zero public writes passed")
