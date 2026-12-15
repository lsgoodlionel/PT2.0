"""Disposable PostgreSQL and real ASGI HTTP synthetic acceptance, no secrets in output."""

import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from .r29_g23_seed import main as seed
from .ptbe.g23_candidate import CASE, CONCEPT, DRAFT, NIST, VERSION
from .ptbe.r29_pg_candidate import CandidatePgDatabase


def main():
    seed()
    credentials = json.loads(Path(os.environ["G23_SESSION_FILE"]).read_text())
    from .r29_g23_entrypoint import app

    client = TestClient(app, base_url="https://testserver")
    checks = 0

    def call(actor, method, path, payload=None, key=None):
        nonlocal checks
        cookie = credentials[actor]
        headers = {"Origin": "https://testserver", "X-CSRF-Token": cookie["pt_csrf"],
                   "Sec-Fetch-Site": "same-origin"}
        if key:
            headers["Idempotency-Key"] = key
        response = client.request(method, path, json=payload, headers=headers, cookies=cookie)
        assert response.headers["cache-control"] == "no-store", (path, response.status_code)
        checks += 1
        return response

    prefix = "/api/v1/g23"
    review = "/api/v1/ops/review-pipeline/cases"
    unknown = call("reader", "GET", prefix + "/concepts/unknown")
    assert unknown.status_code == 404
    before = call("reader", "GET", prefix + "/concepts/" + CONCEPT)
    assert before.status_code == 404 and before.json() == unknown.json()
    assert call("outsider", "GET", prefix + "/entries").status_code == 404
    assert call("reader", "POST", prefix + "/exports", {"concept_id": CONCEPT,
           "expected_version_digest": VERSION}, key="before").status_code == 404
    create = {"case_id": CASE, "domains": ["engineering"], "digest_sha256": VERSION,
              "submitter_id": "submitter", "uploader_id": "uploader", "stakeholders": ["stakeholder"],
              "source_ids": [DRAFT, NIST], "source_classes": {DRAFT: "original", NIST: "open"},
              "idempotency_key": "case-create"}
    result = call("author", "POST", review, create)
    assert result.status_code == 200, result.text
    revision = result.json()["revision"]

    def stage(actor, suffix, payload):
        nonlocal revision
        response = call(actor, "POST", review + "/" + CASE + suffix,
                        {"expected_digest": VERSION, "expected_revision": revision,
                         "idempotency_key": actor + suffix, **payload})
        assert response.status_code == 200, (suffix, response.status_code, response.text)
        revision = response.json()["revision"]
        return response.json()

    assert stage("manager", "/preprocess", {})["model_count"] == 3
    assert stage("manager", "/assignments", {"assignments": [
        {"actor_id": actor, "domain_code": "engineering"}
        for actor in ("expert-a", "expert-b", "expert-c")]})["assigned_count"] == 3
    for actor in ("expert-a", "expert-b", "expert-c"):
        stage(actor, "/opinions", {"verdict": "approve", "reason": "synthetic opinion",
                                   "conflict_declaration": "none"})
    final = stage("admin", "/final", {"verdict": "approve", "reason": "synthetic independent final",
                                       "conflict_declaration": "none"})
    assert final["state"] == "approved_internal" and final["publications"] == 0

    entries = call("reader", "GET", prefix + "/entries")
    assert entries.status_code == 200 and {x["entry_code"] for x in entries.json()["items"]} == {
        "kb.s09.01", "kb.s09.05"}
    for entry in ("kb.s09.01", "kb.s09.05"):
        assert call("reader", "GET", prefix + "/entries/" + entry).json()["topic_id"] == CONCEPT
        items = call("reader", "GET", prefix + "/entries/" + entry + "/concepts")
        assert items.status_code == 200 and items.json()["items"][0]["concept_id"] == CONCEPT
    data = call("reader", "GET", prefix + "/concepts/" + CONCEPT)
    assert data.status_code == 200 and len(data.json()["body_segments"]) == 2
    assert data.json()["published"] is False
    assert len(data.json()["body_segments"][0]["source_refs"]) == 3
    assert len(data.json()["body_segments"][1]["source_refs"]) == 1
    assert call("reader", "GET", prefix + "/concepts/unknown").json() == unknown.json()
    assert call("outsider", "GET", prefix + "/concepts/" + CONCEPT).json() == unknown.json()
    export = call("reader", "POST", prefix + "/exports", {"concept_id": CONCEPT,
                  "expected_version_digest": VERSION}, key="export-one")
    assert export.status_code == 200, export.text
    repeat = call("reader", "POST", prefix + "/exports", {"concept_id": CONCEPT,
                  "expected_version_digest": VERSION}, key="export-one")
    assert repeat.json() == export.json()
    download_path = export.json()["download_path"]
    download = call("reader", "GET", download_path)
    assert download.status_code == 200 and download.json() == data.json()
    assert download.headers["content-disposition"].startswith("attachment;")
    assert call("outsider", "GET", download_path).json() == unknown.json()
    c1 = call("reader", "POST", prefix + "/exports", {"concept_id": CONCEPT,
              "expected_version_digest": VERSION, "block_ids": ["R29-8-C1"]}, key="export-c1")
    c2 = call("reader", "POST", prefix + "/exports", {"concept_id": CONCEPT,
              "expected_version_digest": VERSION, "block_ids": ["R29-8-C2"]}, key="export-c2")
    assert c1.status_code == c2.status_code == 200
    assert [x["block_id"] for x in call("reader", "GET", c1.json()["download_path"]).json()["body_segments"]] == ["R29-8-C1"]
    bad_origin = client.post(prefix + "/internal/blocks/R29-8-C2/rights/export/revoke",
                             json={"expected_revision": 1, "reason": "synthetic revoke", "idempotency_key": "revoke"},
                             headers={"Origin": "https://other.invalid", "X-CSRF-Token": credentials["manager"]["pt_csrf"]},
                             cookies=credentials["manager"])
    assert bad_origin.status_code == 403
    revoke_path = prefix + "/internal/blocks/R29-8-C2/rights/export/revoke"
    revoke = call("manager", "POST", revoke_path,
                  {"expected_revision": 1, "reason": "synthetic revoke", "idempotency_key": "revoke"})
    assert revoke.status_code == 200 and revoke.json() == {"revision": 2, "revoked": True}
    assert call("manager", "POST", revoke_path,
                {"expected_revision": 1, "reason": "synthetic revoke", "idempotency_key": "revoke"}).json() == revoke.json()
    after_c2 = call("reader", "GET", prefix + "/concepts/" + CONCEPT)
    assert after_c2.status_code == 200
    assert after_c2.json()["body_segments"][1]["source_refs"][0]["use_status"]["export"] == "revoked_test_only"
    assert call("reader", "GET", download_path).json() == unknown.json()
    assert call("reader", "GET", c2.json()["download_path"]).json() == unknown.json()
    assert call("reader", "GET", c1.json()["download_path"]).status_code == 200
    assert call("reader", "POST", prefix + "/exports", {"concept_id": CONCEPT,
           "expected_version_digest": VERSION, "block_ids": ["R29-8-C1"]}, key="c1-after").status_code == 200
    c1_revoke = call("manager", "POST", prefix + "/internal/blocks/R29-8-C1/rights/export/revoke",
                     {"expected_revision": 1, "reason": "synthetic C1 revoke", "idempotency_key": "revoke-c1"})
    assert c1_revoke.status_code == 200
    assert call("reader", "GET", c1.json()["download_path"]).json() == unknown.json()
    assert call("reader", "GET", prefix + "/concepts/" + CONCEPT).status_code == 200
    assert call("reader", "POST", prefix + "/exports", {"concept_id": CONCEPT,
           "expected_version_digest": VERSION}, key="after").json() == unknown.json()
    source_revoke = call("manager", "POST", prefix + "/internal/sources/" + NIST + "/revoke",
                         {"expected_revision": 1, "reason": "synthetic version withdrawal",
                          "idempotency_key": "source-revoke"})
    assert source_revoke.status_code == 200
    assert call("reader", "GET", prefix + "/concepts/" + CONCEPT).json() == unknown.json()
    assert call("reader", "GET", prefix + "/entries").json() == unknown.json()
    owner = CandidatePgDatabase(os.environ["G23_OWNER_URL"], verify=False)
    with owner.connection() as c:
        assert c.execute("SELECT marker FROM public_guard WHERE id=1").fetchone()["marker"] == "unchanged"
        assert c.execute("SELECT count(*) AS n FROM g23_exports").fetchone()["n"] == 4
        assert c.execute("SELECT count(*) AS n FROM g23_audit").fetchone()["n"] == 7
    Path(os.environ["G23_SESSION_FILE"]).unlink(missing_ok=True)
    print(json.dumps({"status": "PASS", "http_checks": checks, "model_runs": 3,
                      "experts": 3, "works": 2, "uses_per_block": 5, "public_guard": "unchanged"}))


if __name__ == "__main__":
    main()
