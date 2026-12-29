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


def make_catalog(directory, code):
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
    return {"base_digest": manifest.digest_sha256, "base_version": manifest.package_version,
            "concept": {k: concept[k] for k in ("code", "title", "domain_codes")}, "paths": paths}


class PlacementRequest(BaseModel):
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
        body = json.dumps(record, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(body.encode()).hexdigest()
        manifest = {"package_version": "placement-trial", "digest_sha256": digest}
        with db.transaction() as conn:
            if not has_role(conn, actor["id"], "knowledge_editor", "*"):
                raise error(403, "ACCESS_DENIED", "需要编辑身份")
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
    args = parser.parse_args()
    args.output.write_text(json.dumps(make_catalog(args.package, args.concept), ensure_ascii=False))
