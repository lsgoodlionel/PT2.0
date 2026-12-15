"""Isolated PG + ASGI HTTP acceptance; synthetic secrets never printed."""

import csv
import io
import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from .ptbe.g23_candidate import CASE as G23_CASE, CONCEPT, DRAFT, NIST, VERSION
from .ptbe.i34_candidate import CASE, H3_SOURCE, V2, _csv_safe
from .ptbe.r29_pg_candidate import CandidatePgDatabase


def main():
    credentials = json.loads(Path(os.environ["G23_SESSION_FILE"]).read_text())
    from .r29_i34_entrypoint import app

    client = TestClient(app, base_url="https://testserver")
    count = 0

    def call(actor, method, path, payload=None, key=None, origin="https://testserver"):
        nonlocal count
        cookie = credentials[actor]
        headers = {"Origin": origin, "X-CSRF-Token": cookie["pt_csrf"],
                   "Sec-Fetch-Site": "same-origin"}
        if key:
            headers["Idempotency-Key"] = key
        response = client.request(method, path, json=payload, headers=headers, cookies=cookie)
        assert response.headers["cache-control"] == "no-store"
        count += 1
        return response

    prefix = "/api/v1/i34"
    review = "/api/v1/ops/review-pipeline/cases"
    unknown = call("reader", "GET", prefix + "/concepts/unknown")
    assert unknown.status_code == 404
    assert call("reader", "GET", prefix + "/concepts/" + CONCEPT).json() == unknown.json()
    assert call("outsider", "GET", prefix + "/navigation").json() == unknown.json()
    first = call("reader", "GET", prefix + "/navigation?limit=3")
    assert first.status_code == 200 and len(first.json()["items"]) == 3 and first.json()["next_cursor"]
    page2 = call("reader", "GET", prefix + "/navigation?limit=3&cursor=" + first.json()["next_cursor"])
    page3 = call("reader", "GET", prefix + "/navigation?limit=3&cursor=" + page2.json()["next_cursor"])
    routes = [x["route_id"] for page in (first, page2, page3) for x in page.json()["items"]]
    assert len(routes) == len(set(routes)) == 8 and page3.json()["next_cursor"] is None
    for route_id in routes:
        fwd = call("reader", "GET", prefix + "/navigation/" + route_id + "?direction=forward")
        rev = call("reader", "GET", prefix + "/navigation/" + route_id + "?direction=reverse")
        assert fwd.status_code == rev.status_code == 200
        assert [x["code"] for x in fwd.json()["steps"]] == list(reversed(
            [x["code"] for x in rev.json()["steps"]]))
        assert fwd.json()["relation"]["label_candidate"] is None
        assert rev.json()["relation"]["inverse_label_pending_review"] is True
        assert fwd.json()["published"] is False
    assert call("reader", "GET", prefix + "/navigation/by-code/test.r29.i3.concept.c.car").status_code == 200
    assert call("reader", "GET", prefix + "/navigation/unknown").json() == unknown.json()

    def review_case(case_id, digest, sources):
        create = {"case_id": case_id, "domains": ["engineering"], "digest_sha256": digest,
                  "submitter_id": "submitter", "uploader_id": "uploader", "stakeholders": ["stakeholder"],
                  "source_ids": sources, "source_classes": {x: "open" if x == NIST else "original" for x in sources},
                  "idempotency_key": case_id + ":create"}
        response = call("author", "POST", review, create)
        assert response.status_code == 200, (case_id, response.status_code, response.text)
        revision = response.json()["revision"]

        def stage(actor, suffix, payload):
            nonlocal revision
            response = call(actor, "POST", review + "/" + case_id + suffix,
                            {"expected_digest": digest, "expected_revision": revision,
                             "idempotency_key": case_id + ":" + actor + suffix, **payload})
            assert response.status_code == 200, (case_id, suffix, response.status_code, response.text)
            revision = response.json()["revision"]
            return response.json()

        assert stage("manager", "/preprocess", {})["model_count"] == 3
        assert stage("manager", "/assignments", {"assignments": [
            {"actor_id": x, "domain_code": "engineering"} for x in ("expert-a", "expert-b", "expert-c")]})[
            "assigned_count"] == 3
        for expert in ("expert-a", "expert-b", "expert-c"):
            stage(expert, "/opinions", {"verdict": "approve", "reason": "synthetic opinion",
                                         "conflict_declaration": "none"})
        final = stage("admin", "/final", {"verdict": "approve", "reason": "synthetic final",
                                           "conflict_declaration": "none"})
        assert final["state"] == "approved_internal" and final["publications"] == 0

    review_case(G23_CASE, VERSION, [DRAFT, NIST])
    assert call("reader", "GET", prefix + "/concepts/" + CONCEPT).json() == unknown.json()
    history = call("reader", "GET", prefix + "/concepts/" + CONCEPT + "/versions")
    assert [x["version_id"] for x in history.json()["items"]] == ["v1"]
    review_case(CASE, V2, [DRAFT, H3_SOURCE, NIST])
    current = call("reader", "GET", prefix + "/concepts/" + CONCEPT)
    assert current.status_code == 200 and current.json()["version_id"] == "v2"
    assert [x["block_id"] for x in current.json()["body_segments"]] == [
        "R29-8-C1", "R29-8-C2", "R29-H3-C3", "R29-H3-C4"]
    assert len(current.json()["body_segments"][2]["source_refs"]) == 3
    assert len(current.json()["body_segments"][3]["source_refs"]) == 3
    versions = call("reader", "GET", prefix + "/concepts/" + CONCEPT + "/versions")
    assert [x["version_id"] for x in versions.json()["items"]] == ["v1", "v2"]
    old = call("reader", "GET", prefix + "/concepts/" + CONCEPT + "/versions/v1")
    assert old.status_code == 200 and len(old.json()["body_segments"]) == 2
    assert call("outsider", "GET", prefix + "/concepts/" + CONCEPT).json() == unknown.json()

    def ticket(fmt, blocks, key):
        response = call("reader", "POST", prefix + "/exports",
                        {"concept_id": CONCEPT, "version_id": "v2", "expected_version_digest": V2,
                         "format": fmt, "block_ids": blocks}, key=key)
        assert response.status_code == 200, (fmt, response.status_code, response.text)
        return response.json()

    whole_json = ticket("json", None, "whole-json")
    whole_md = ticket("markdown", None, "whole-md")
    whole_csv = ticket("csv", None, "whole-csv")
    c3_json = ticket("json", ["R29-H3-C3"], "c3-json")
    c4_json = ticket("json", ["R29-H3-C4"], "c4-json")
    assert ticket("json", ["R29-H3-C3"], "c3-json") == c3_json
    json_download = call("reader", "GET", whole_json["download_path"])
    assert json_download.status_code == 200 and len(json_download.json()["body_segments"]) == 4
    assert json_download.headers["content-disposition"].startswith("attachment;")
    md_download = call("reader", "GET", whole_md["download_path"])
    assert md_download.status_code == 200 and "R29-H3-C4" in md_download.text
    csv_download = call("reader", "GET", whole_csv["download_path"])
    assert csv_download.status_code == 200 and csv_download.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(csv_download.content[3:].decode("utf-8"))))
    assert len(rows) == 11 and rows[0][0] == "version_id"
    assert _csv_safe(" =payload") == "' =payload"
    assert call("outsider", "GET", whole_json["download_path"]).json() == unknown.json()
    assert call("reader", "POST", prefix + "/exports", {"concept_id": CONCEPT,
           "version_id": "v2", "expected_version_digest": VERSION, "format": "csv"}, key="stale").status_code == 409
    bad_origin = call("manager", "POST", prefix + "/internal/blocks/R29-H3-C4/rights/export/revoke",
                      {"expected_revision": 1, "reason": "synthetic", "idempotency_key": "bad-origin"},
                      origin="https://other.invalid")
    assert bad_origin.status_code == 403
    revoke_path = prefix + "/internal/blocks/R29-H3-C4/rights/export/revoke"
    revoke_payload = {"expected_revision": 1, "reason": "synthetic C4 export withdrawal",
                      "idempotency_key": "c4-revoke"}
    revoke = call("manager", "POST", revoke_path, revoke_payload)
    assert revoke.status_code == 200 and revoke.json() == {"revision": 2, "revoked": True}
    assert call("manager", "POST", revoke_path, revoke_payload).json() == revoke.json()
    after = call("reader", "GET", prefix + "/concepts/" + CONCEPT)
    assert after.status_code == 200
    assert after.json()["body_segments"][3]["use_status"]["export"] == "revoked_test_only"
    assert call("reader", "GET", whole_json["download_path"]).json() == unknown.json()
    assert call("reader", "GET", whole_md["download_path"]).json() == unknown.json()
    assert call("reader", "GET", whole_csv["download_path"]).json() == unknown.json()
    assert call("reader", "GET", c4_json["download_path"]).json() == unknown.json()
    assert call("reader", "GET", c3_json["download_path"]).status_code == 200
    assert ticket("markdown", ["R29-H3-C3"], "c3-after")["format"] == "markdown"
    source_revoke = call("manager", "POST", prefix + "/internal/sources/" + NIST + "/revoke",
                         {"expected_revision": 1, "reason": "synthetic source version withdrawal",
                          "idempotency_key": "source-revoke"})
    assert source_revoke.status_code == 200
    assert call("reader", "GET", prefix + "/concepts/" + CONCEPT).json() == unknown.json()
    assert call("reader", "GET", c3_json["download_path"]).json() == unknown.json()
    assert call("reader", "GET", prefix + "/concepts/" + CONCEPT + "/versions/v1").json() == unknown.json()

    owner = CandidatePgDatabase(os.environ["G23_OWNER_URL"], verify=False)
    with owner.connection() as c:
        assert c.execute("SELECT marker FROM public_guard WHERE id=1").fetchone()["marker"] == "unchanged"
        assert c.execute("SELECT count(*) AS n FROM i34_navigation").fetchone()["n"] == 8
        assert c.execute("SELECT count(*) AS n FROM i34_versions").fetchone()["n"] == 2
        assert c.execute("SELECT count(*) AS n FROM i34_exports").fetchone()["n"] == 6
        assert c.execute("SELECT count(*) AS n FROM i34_audit").fetchone()["n"] == 8
    print(json.dumps({"status": "PASS", "asgi_http_checks": count, "candidate_routes": 8,
                      "versions": 2, "blocks_current": 4, "formats": 3,
                      "public_guard": "unchanged", "production_published": False}))


if __name__ == "__main__":
    main()
