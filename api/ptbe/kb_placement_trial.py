"""One-concept placement review, explicitly enabled in an isolated trial."""
import argparse
import hashlib
import json
from pathlib import Path
from uuid import UUID

from fastapi import Depends, Response
from pydantic import BaseModel, Field

from .domain import has_role, now
from .kb_review import begin_staged_review
from .kb_staging import preflight


def placement_rule(queue, concept, paths):
    matches = [r for r in queue if r.get("stable_code") == concept["code"]
               and r.get("partition") == "10_existing_unplaced_concepts"]
    if len(matches) != 1:
        raise ValueError("manual_review_ambiguous_queue")
    row = matches[0]
    target = row.get("parent_or_endpoint")
    if (not isinstance(target, str) or target not in paths or not concept["domain_codes"]
            or row.get("current_recommendation") != "current_version_registered_candidate_placement_pending"
            or row.get("included_in_locked_denominator") is not False):
        raise ValueError("manual_review_scope_or_target")
    refs = [item for item in row.get("evidence_locator_or_gap", []) if isinstance(item, dict)
            and item.get("source_id") in concept["source_codes"] and item.get("locator")]
    if not refs or not row.get("semantic_or_identity_gap"):
        raise ValueError("manual_review_missing_evidence")
    summary = (concept.get("summary") or "").strip().rstrip("。")
    if not summary:
        raise ValueError("manual_review_missing_summary")
    reason = (f"根据概念摘要（{summary}），建议在本版通过“{' › '.join(paths[target])}”"
              f"查找“{concept['title']}”。安放时需保留以下边界：{row['semantic_or_identity_gap']}。")
    if len(reason) > 1500:
        raise ValueError("manual_review_reason_too_long")
    return {"generated_reason": reason, "queue_id": row["queue_id"], "directory": target,
            "identity_check": row["semantic_or_identity_gap"], "domains": concept["domain_codes"],
            "references": [{"source": r["source_id"], "locator": r["locator"]} for r in refs]}


def make_catalog(directory, code, queue=None):
    manifest, rows = preflight(directory)
    concept = next(c for c in rows["concepts"] if c["code"] == code and c["op"] != "archive")
    if any(p["concept_code"] == code and p["op"] != "archive" for p in rows["placements"]):
        raise ValueError("concept_already_placed")
    categories = {c["code"]: c for c in rows["categories"] if c["op"] != "archive"}
    paths = {}
    for key, cat in categories.items():
        if not cat["parent_code"]:
            continue
        current = cat
        names = []
        while current:
            names.append(current["title"])
            if not current["parent_code"]:
                paths[key] = list(reversed(names))
                break
            current = categories.get(current["parent_code"])
    catalog = {"base_digest": manifest.digest_sha256, "base_version": manifest.package_version,
            "concept": {k: concept[k] for k in ("code", "title", "domain_codes")}, "paths": paths}
    if queue is not None:
        catalog["workflow"] = placement_rule(queue, concept, paths)
    return catalog


def active_request(conn, base_digest, code, pid):
    rows = conn.execute("SELECT r.payload_json,s.state FROM kb_staging_records r "
                        "JOIN kb_package_review_sessions s ON s.package_id=r.package_id "
                        "WHERE r.kind='placement_request' AND r.package_id<>? AND s.state<>'rejected'", (pid,))
    for row in rows:
        request = json.loads(row["payload_json"])
        if request["base_digest"] == base_digest and request["concept"]["code"] == code:
            return row["state"]
    return None



class PlacementRequest(BaseModel):
    identity_checked: bool = False
    request_id: UUID
    directory: str
    reason: str = Field(min_length=1, max_length=1500)


def register(app, db, catalog, session_actor, write_actor, load_visible, error):
    @app.get("/api/v1/ops/placement-trial/catalog")
    def choices(response: Response, actor=Depends(session_actor)):
        with db.connection() as conn:
            if not has_role(conn, actor["id"], "knowledge_editor", "*"):
                raise error(403, "ACCESS_DENIED", "需要编辑身份")
        response.headers["Cache-Control"] = "no-store"
        return catalog

    @app.post("/api/v1/ops/placement-trial/proposals")
    def submit(data: PlacementRequest, actor=Depends(write_actor)):
        reason = data.reason.strip()
        if not reason or data.directory not in catalog["paths"]:
            raise error(422, "VALIDATION_FAILED", "请选择有效目录并填写安放理由")
        pid = "placement-" + str(data.request_id)
        record = {"concept": catalog["concept"], "base_digest": catalog["base_digest"],
                  "category_code": data.directory, "directory_path": catalog["paths"][data.directory],
                  "reason": reason, "editor": actor["id"]}
        rule = catalog.get("workflow")
        if rule:
            if not data.identity_checked or data.directory != rule["directory"]:
                raise error(422, "MANUAL_REVIEW_REQUIRED", "请核对概念边界并选择待裁目录；其他目录需重新审题")
            record["workflow"] = rule
            record["identity_checked"] = True
        body = json.dumps(record, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(body.encode()).hexdigest()
        manifest = {"package_version": "placement-trial", "digest_sha256": digest}
        with db.transaction() as conn:
            if not has_role(conn, actor["id"], "knowledge_editor", "*"):
                raise error(403, "ACCESS_DENIED", "需要编辑身份")
            if rule:
                if db.postgres:
                    lock_key = catalog["base_digest"] + ":" + catalog["concept"]["code"]
                    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?,0))", (lock_key,))
                existing = conn.execute("SELECT 1 FROM kb_staging_packages WHERE package_id=?", (pid,)).fetchone()
                if not existing and active_request(conn, catalog["base_digest"], catalog["concept"]["code"], pid):
                    raise error(409, "PLACEMENT_EXISTS", "此版本已有在审或已通过的安放申请，请查看原记录")
            result = conn.execute("INSERT INTO kb_staging_packages VALUES (?,?,?,?,?) "
                                  "ON CONFLICT(package_id) DO NOTHING",
                                  (pid, digest, json.dumps(manifest), "candidate_unreviewed", now()))
            if result.rowcount:
                for kind, code, payload in (("concepts", catalog["concept"]["code"], catalog["concept"]),
                                            ("placement_request", data.directory, record)):
                    conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                                 (pid, kind, 1, code, json.dumps(payload)))
                begin_staged_review(conn, pid, actor["id"], digest)
            else:
                saved = conn.execute("SELECT digest_sha256 FROM kb_staging_packages WHERE package_id=?",
                                     (pid,)).fetchone()
                if saved["digest_sha256"] != digest:
                    raise error(409, "REVIEW_CONFLICT", "此提交已用于其他安放内容")
        return {"package_id": pid}

    @app.get("/api/v1/ops/placement-trial/proposals/{pid}")
    def detail(pid: str, response: Response, actor=Depends(session_actor)):
        load_visible(pid, actor)
        with db.connection() as conn:
            row = conn.execute("SELECT r.payload_json,s.state FROM kb_staging_records r "
                               "JOIN kb_package_review_sessions s ON s.package_id=r.package_id "
                               "JOIN kb_staging_packages p ON p.package_id=s.package_id AND p.digest_sha256=s.digest_sha256 "
                               "WHERE r.package_id=? AND r.kind='placement_request'", (pid,)).fetchone()
        if not row:
            raise error(404, "RESOURCE_NOT_FOUND", "没有这条安放申请")
        record = json.loads(row["payload_json"])
        response.headers["Cache-Control"] = "no-store"
        return {**record, "approved_path": (record["directory_path"] + [record["concept"]["title"]]
                                            if row["state"] == "approved_internal" else None)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("package")
    parser.add_argument("concept")
    parser.add_argument("output", type=Path)
    parser.add_argument("--queue", type=Path, help="内部逐项裁定 NDJSON")
    args = parser.parse_args()
    queue = [json.loads(line) for line in args.queue.read_text().splitlines() if line.strip()] if args.queue else None
    args.output.write_text(json.dumps(make_catalog(args.package, args.concept, queue), ensure_ascii=False))
