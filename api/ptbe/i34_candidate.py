"""Isolated I3/I4 candidate navigation, versioned original blocks and exports."""

import csv
import hashlib
import io
import json
import secrets
from datetime import datetime, timezone

from fastapi import HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .g23_candidate import (CASE as G23_CASE, CONCEPT, DRAFT, MAPPING, NIST,
                            NIST_VERSION, PARAGRAPHS, RECEIPT, VERSION,
                            _active, _hidden, _read_exact, _stamp)


CASE = "i34-maintenance-four-block-review"
H3_SOURCE = "project-original:R29-H3:maintenance-addendum:v0.1"
H3_DRAFT = "f64645a54a6cb2764067050ecb9b7672785796a0cebf104a525d0ff5286bcaf9"
H3_FIXTURE = "4215b19fa7f0cdf08d0647bf0750577c655a5d7fb616c89acb4fac679ca1cc3b"
H3_SEGMENTS = "1316443ac7925f68fa461185863edfee081e9a252ab2d545ebf902c0e8757f68"
FOUR_BODY = "dbea0d06cec0b7a669e829c1b972512690958a094f7b2403189cb0ddc2ccb8d9"
FOUR_MANIFEST = "9eca5c16dbeae88360bac481e86bdd7725546db7f2dfaf26f46873d625efb9d6"
NAV_PROJECTION = "3ceb0cfb26eb0d25c2d0427ca39935dc777cb45463c1c7dc1c040098a12be51e"
NAV_DELTA = "f08e538239475da8c3e202d3c73aec2abc1d0f99d80d7298d07e5089b3957972"
ROUTE_CONTRACT = "8b037ee7a8bafd7d35375b645846ce5212f1175cff3bcd86dea69a77ef119a5a"
V2 = FOUR_BODY
H3_BLOCKS = {"R29-H3-C3": "b5144e16e2ce4a65fb3f1631761c29d12ba78f04ea2b1e403943dda56d835ad0",
             "R29-H3-C4": "840fdb2d26699f800bb429719a9e69a5a0746fa7c728ff394a20ffcf6c7b9c56"}
BLOCKS = {**PARAGRAPHS, **H3_BLOCKS}
VERSIONS = {"v1": (VERSION, tuple(PARAGRAPHS)), "v2": (V2, tuple(BLOCKS))}
USE_CODES = ("public_display", "adaptation", "excerpt", "link", "export")


def install_i34_schema(db):
    """Explicit unnumbered schema for an isolated PostgreSQL test database only."""
    with db.transaction() as c:
        c.execute("CREATE TABLE i34_versions (version_id TEXT PRIMARY KEY,digest TEXT NOT NULL UNIQUE,"
                  "parent_version_id TEXT REFERENCES i34_versions(version_id),blocks_json TEXT NOT NULL,"
                  "case_id TEXT NOT NULL,source_digest TEXT NOT NULL,created_at TEXT NOT NULL)")
        c.execute("CREATE TABLE i34_head (singleton INTEGER PRIMARY KEY CHECK(singleton=1),"
                  "version_id TEXT NOT NULL REFERENCES i34_versions(version_id))")
        c.execute("CREATE TABLE i34_version_events (id BIGSERIAL PRIMARY KEY,version_id TEXT NOT NULL "
                  "REFERENCES i34_versions(version_id),action TEXT NOT NULL,source_digest TEXT NOT NULL,"
                  "at TEXT NOT NULL)")
        c.execute("CREATE TABLE i34_navigation (route_id TEXT PRIMARY KEY,entry_id TEXT NOT NULL UNIQUE,"
                  "forward_json TEXT NOT NULL,reverse_json TEXT NOT NULL,metadata_json TEXT NOT NULL)")
        c.execute("CREATE TABLE i34_exports (export_id TEXT PRIMARY KEY,actor_id TEXT NOT NULL REFERENCES actors(id),"
                  "version_id TEXT NOT NULL REFERENCES i34_versions(version_id),version_digest TEXT NOT NULL,"
                  "format TEXT NOT NULL CHECK(format IN ('json','markdown','csv')),blocks_json TEXT NOT NULL,"
                  "key_digest TEXT NOT NULL,request_digest TEXT NOT NULL,UNIQUE(actor_id,key_digest))")
        c.execute("CREATE TABLE i34_idempotency (actor_id TEXT NOT NULL,action TEXT NOT NULL,key_digest TEXT NOT NULL,"
                  "request_digest TEXT NOT NULL,response_json TEXT NOT NULL,PRIMARY KEY(actor_id,action,key_digest))")
        c.execute("CREATE TABLE i34_audit (id BIGSERIAL PRIMARY KEY,actor_id TEXT NOT NULL,"
                  "action TEXT NOT NULL,target_id TEXT NOT NULL,at TEXT NOT NULL)")


class ExportRequest(BaseModel):
    concept_id: str
    version_id: str
    expected_version_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    format: str
    block_ids: list[str] | None = None


class RevokeRequest(BaseModel):
    expected_revision: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=500)
    idempotency_key: str = Field(min_length=1, max_length=200)


def _source(block):
    return DRAFT if block in PARAGRAPHS else H3_SOURCE


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _csv_safe(value):
    value = str(value)
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def mount_i34(app, db, sessions, *, paths):
    prefix = "/api/v1/i34"

    def subject(request, write=False):
        actor = sessions.resolve_subject(request)
        if not actor:
            raise HTTPException(401, "AUTH_REQUIRED")
        if write and not sessions.verify_write(request, actor):
            raise HTTPException(403, "ACCESS_DENIED")
        return actor

    def inputs():
        old = _read_exact(paths["old_draft"], VERSION).decode("utf-8").strip().split("\n\n")
        new = _read_exact(paths["h3_draft"], H3_DRAFT).decode("utf-8").strip().split("\n\n")
        four = _read_exact(paths["four_body"], FOUR_BODY).decode("utf-8").strip().split("\n\n")
        manifest = json.loads(_read_exact(paths["four_manifest"], FOUR_MANIFEST))
        old_receipt = json.loads(_read_exact(paths["old_receipt"], RECEIPT))
        old_mapping = json.loads(_read_exact(paths["old_mapping"], MAPPING))
        fixture = json.loads(_read_exact(paths["h3_fixture"], H3_FIXTURE))
        source_segments = json.loads(_read_exact(paths["h3_segments"], H3_SEGMENTS))
        if (len(old) != 2 or len(new) != 2 or len(four) != 4 or four != old + new or
                len(old_mapping["blocks"]) != 2 or len(fixture["blocks"]) != 2 or
                [x["block_id"] for x in manifest["blocks"]] != list(BLOCKS) or
                manifest["body_sha256"] != FOUR_BODY):
            raise HTTPException(503, "AUTHORITY_UNAVAILABLE")
        content = dict(zip(BLOCKS, four))
        if any(hashlib.sha256(content[k].encode()).hexdigest() != v for k, v in BLOCKS.items()):
            raise HTTPException(503, "AUTHORITY_UNAVAILABLE")
        if [x["block_id"] for x in fixture["blocks"]] != list(H3_BLOCKS):
            raise HTTPException(503, "AUTHORITY_UNAVAILABLE")
        by_fragment = {x["segment_id"]: x for x in source_segments}
        refs = {}
        for block in old_mapping["blocks"]:
            refs[block["block_id"]] = [{"source_id": NIST, "label": "NIST 制造设备维护资料",
                "fragment_id": r["fragment_id"], "source_version": r["source_version"],
                "locator": {"fragment_sha256": r["fragment_sha256"], "source_sha256": r["source_sha256"]},
                "url": old_receipt["source_url"]} for r in block["references"]]
        for block in fixture["blocks"]:
            refs[block["block_id"]] = []
            for fragment in block["source_segment_ids"]:
                item = by_fragment.get(fragment)
                if not item or item["source_sha256"] != NIST_VERSION:
                    raise HTTPException(503, "AUTHORITY_UNAVAILABLE")
                refs[block["block_id"]].append({"source_id": NIST, "label": "NIST 制造设备维护资料",
                    "fragment_id": fragment, "source_version": item["source_version"],
                    "locator": {"fragment_sha256": item["normalized_sha256"],
                                "source_sha256": item["source_sha256"]}, "url": old_receipt["source_url"]})
        return content, refs

    def approved(c, case_id, digest):
        case = c.execute("SELECT state,digest_sha256,round FROM r29b2_cases WHERE id=?", (case_id,)).fetchone()
        if not case or case["state"] != "approved_internal" or case["digest_sha256"] != digest:
            _hidden()
        decision = c.execute("SELECT verdict,digest_sha256 FROM r29b2_finals WHERE case_id=? AND round=?",
                             (case_id, case["round"])).fetchone()
        if not decision or decision["verdict"] != "approve" or decision["digest_sha256"] != digest:
            _hidden()

    def grant(c, actor):
        row = c.execute("SELECT expires_at,revoked FROM g23_reader_grants WHERE actor_id=?", (actor,)).fetchone()
        if not row or row["revoked"] or not _active(row["expires_at"]):
            _hidden()

    def gate(c, actor, version_id, *, export_blocks=()):
        grant(c, actor)
        if version_id not in VERSIONS:
            _hidden()
        digest, blocks = VERSIONS[version_id]
        version = c.execute("SELECT digest,blocks_json,case_id FROM i34_versions WHERE version_id=?",
                            (version_id,)).fetchone()
        if not version or version["digest"] != digest or json.loads(version["blocks_json"]) != list(blocks):
            raise HTTPException(503, "AUTHORITY_UNAVAILABLE")
        approved(c, G23_CASE, VERSION)
        if version_id == "v2":
            approved(c, CASE, V2)
        needed_sources = {DRAFT: VERSION, NIST: NIST_VERSION}
        if version_id == "v2":
            needed_sources[H3_SOURCE] = H3_DRAFT
        sources = c.execute("SELECT source_id,version_digest,active FROM g23_source_versions").fetchall()
        active_sources = {(r["source_id"], r["version_digest"]) for r in sources if r["active"]}
        if not set(needed_sources.items()).issubset(active_sources):
            _hidden()
        rights = c.execute("SELECT source_id,block_id,version_digest,use_code,decision,expires_at FROM g23_rights").fetchall()
        allowed = {(r["source_id"], r["block_id"], r["use_code"]) for r in rights
                   if r["version_digest"] == needed_sources.get(r["source_id"]) and
                   r["decision"] == "allow" and _active(r["expires_at"])}
        required = {(_source(b), b, use) for b in blocks for use in ("public_display", "excerpt", "link")}
        required.update({(NIST, "*", use) for use in ("public_display", "excerpt", "link")})
        required.update({(_source(b), b, "export") for b in export_blocks})
        if export_blocks:
            required.add((NIST, "*", "export"))
        if not required.issubset(allowed):
            _hidden()
        return allowed

    def projection(version_id, selected, content, refs, rights):
        digest, _ = VERSIONS[version_id]
        segments = []
        for block in selected:
            permitted_export = ((_source(block), block, "export") in rights and
                                (NIST, "*", "export") in rights)
            safe_refs = [{**r, "use_status": {"link": "allowed_test_only", "excerpt": "allowed_test_only",
                           "export": "allowed_test_only" if permitted_export else "revoked_test_only"}}
                         for r in refs[block]]
            segments.append({"block_id": block, "text": content[block], "paragraph_digest": BLOCKS[block],
                             "source_refs": safe_refs,
                             "use_status": {"public_display": "allowed_test_only",
                                            "export": "allowed_test_only" if permitted_export else "revoked_test_only"}})
        return {"concept_id": CONCEPT, "version_id": version_id, "version_digest": digest,
                "title": "制造设备维护研究概述", "visible_summary": "设备维护方式、成本和研究适用范围的内部测试稿。",
                "body_segments": segments, "synthetic_internal_preview": True, "published": False}

    def authorized(actor, version_id, *, export_blocks=(), selected=None):
        with db.connection() as c:
            gate(c, actor, version_id, export_blocks=export_blocks)
            content, refs = inputs()
            rights = gate(c, actor, version_id, export_blocks=export_blocks)
            return projection(version_id, selected or VERSIONS[version_id][1], content, refs, rights)

    @app.get(prefix + "/navigation")
    def navigation(request: Request, cursor: str = "", limit: int = 8):
        actor = subject(request)
        if not 1 <= limit <= 8:
            raise HTTPException(422, "VALIDATION_FAILED")
        with db.connection() as c:
            grant(c, actor)
            rows = c.execute("SELECT route_id,entry_id,forward_json,reverse_json,metadata_json FROM i34_navigation "
                             "WHERE route_id>? ORDER BY route_id LIMIT ?", (cursor, limit + 1)).fetchall()
            grant(c, actor)
        items = []
        for row in rows[:limit]:
            meta = json.loads(row["metadata_json"])
            items.append({"route_id": row["route_id"], "entry_id": row["entry_id"],
                          "root_title": meta["root_title"], "life_title": meta["life_title"],
                          "subject_title": meta["subject_title"],
                          "forward_start": json.loads(row["forward_json"])[0],
                          "reverse_start": json.loads(row["reverse_json"])[0],
                          "synthetic_internal_preview": True, "published": False})
        return {"items": items, "next_cursor": items[-1]["route_id"] if len(rows) > limit else None}

    @app.get(prefix + "/navigation/by-code/{code}")
    def by_code(code: str, request: Request):
        actor = subject(request)
        with db.connection() as c:
            grant(c, actor)
            rows = c.execute("SELECT route_id,entry_id,forward_json,reverse_json FROM i34_navigation ORDER BY route_id").fetchall()
            grant(c, actor)
        items = []
        for row in rows:
            directions = [d for d in ("forward", "reverse") if code in json.loads(row[d + "_json"])]
            if directions:
                items.append({"route_id": row["route_id"], "entry_id": row["entry_id"],
                              "directions": directions})
        if not items:
            _hidden()
        return {"items": items, "next_cursor": None}

    @app.get(prefix + "/navigation/{route_id}")
    def route(route_id: str, request: Request, direction: str = "forward"):
        actor = subject(request)
        if direction not in ("forward", "reverse"):
            raise HTTPException(422, "VALIDATION_FAILED")
        with db.connection() as c:
            grant(c, actor)
            row = c.execute("SELECT * FROM i34_navigation WHERE route_id=?", (route_id,)).fetchone()
            if not row:
                _hidden()
            grant(c, actor)
        codes = json.loads(row[direction + "_json"])
        meta = json.loads(row["metadata_json"])
        names = meta["titles"]
        steps = [{"code": code, "title": names.get(code),
                  "kind": "relation" if code == meta["relation_id"] else
                  "concept" if ".concept." in code else "category"} for code in codes]
        return {"route_id": route_id, "entry_id": row["entry_id"], "direction": direction,
                "steps": steps, "relation": {"relation_id": meta["relation_id"],
                "type_code": meta["type_code"], "label_candidate": None,
                "source_code": meta["source_code"], "source_locator": meta["source_locator"],
                "candidate_only": True, "inverse_label_pending_review": True},
                "synthetic_internal_preview": True, "published": False}

    @app.get(prefix + "/concepts/{concept_id}/versions")
    def versions(concept_id: str, request: Request):
        actor = subject(request)
        if concept_id != CONCEPT:
            _hidden()
        items = []
        for version_id in ("v1", "v2"):
            try:
                authorized(actor, version_id)
            except HTTPException as exc:
                if exc.status_code == 404:
                    continue
                raise
            with db.connection() as c:
                row = c.execute("SELECT v.digest,v.parent_version_id,v.blocks_json,e.action FROM i34_versions v "
                                "JOIN i34_version_events e ON e.version_id=v.version_id "
                                "WHERE v.version_id=?", (version_id,)).fetchone()
            if row:
                items.append({"version_id": version_id, "digest": row["digest"],
                              "parent_version_id": row["parent_version_id"],
                              "block_count": len(json.loads(row["blocks_json"])),
                              "processing_event": row["action"]})
        if not items:
            _hidden()
        return {"items": items, "next_cursor": None}

    @app.get(prefix + "/concepts/{concept_id}/versions/{version_id}")
    def version_detail(concept_id: str, version_id: str, request: Request):
        actor = subject(request)
        if concept_id != CONCEPT or version_id not in VERSIONS:
            _hidden()
        return authorized(actor, version_id)

    @app.get(prefix + "/concepts/{concept_id}")
    def current(concept_id: str, request: Request):
        actor = subject(request)
        if concept_id != CONCEPT:
            _hidden()
        with db.connection() as c:
            row = c.execute("SELECT version_id FROM i34_head WHERE singleton=1").fetchone()
        if not row or row["version_id"] not in VERSIONS:
            raise HTTPException(503, "AUTHORITY_UNAVAILABLE")
        return authorized(actor, row["version_id"])

    @app.post(prefix + "/exports")
    def create_export(payload: ExportRequest, request: Request):
        actor = subject(request, True)
        key = request.headers.get("Idempotency-Key", "")
        if not key or len(key) > 200 or payload.format not in ("json", "markdown", "csv"):
            raise HTTPException(422, "VALIDATION_FAILED")
        if payload.concept_id != CONCEPT or payload.version_id not in VERSIONS:
            _hidden()
        digest, all_blocks = VERSIONS[payload.version_id]
        if payload.expected_version_digest != digest:
            raise HTTPException(409, "STATE_CONFLICT")
        selected = list(all_blocks) if payload.block_ids is None else payload.block_ids
        if not selected or len(set(selected)) != len(selected) or not set(selected).issubset(all_blocks):
            raise HTTPException(422, "VALIDATION_FAILED")
        selected = [block for block in all_blocks if block in selected]
        with db.transaction() as c:
            gate(c, actor, payload.version_id, export_blocks=selected)
            inputs()
            key_digest, request_digest = hashlib.sha256(key.encode()).hexdigest(), _hash(
                [payload.concept_id, payload.version_id, digest, payload.format, selected])
            old = c.execute("SELECT export_id,request_digest FROM i34_exports WHERE actor_id=? AND key_digest=?",
                            (actor, key_digest)).fetchone()
            if old and old["request_digest"] != request_digest:
                raise HTTPException(409, "STATE_CONFLICT")
            export_id = old["export_id"] if old else secrets.token_urlsafe(24)
            if not old:
                c.execute("INSERT INTO i34_exports VALUES (?,?,?,?,?,?,?,?)",
                          (export_id, actor, payload.version_id, digest, payload.format,
                           json.dumps(selected), key_digest, request_digest))
                c.execute("INSERT INTO i34_audit(actor_id,action,target_id,at) VALUES (?,?,?,?)",
                          (actor, "export.create", export_id, _stamp()))
            gate(c, actor, payload.version_id, export_blocks=selected)
        return {"export_id": export_id, "download_path": prefix + "/exports/" + export_id + "/download",
                "version_id": payload.version_id, "format": payload.format}

    @app.get(prefix + "/exports/{export_id}/download")
    def download(export_id: str, request: Request):
        actor = subject(request)
        with db.connection() as c:
            row = c.execute("SELECT actor_id,version_id,version_digest,format,blocks_json FROM i34_exports "
                            "WHERE export_id=?", (export_id,)).fetchone()
            if not row or row["actor_id"] != actor or row["version_id"] not in VERSIONS or (
                    row["version_digest"] != VERSIONS[row["version_id"]][0]):
                _hidden()
            selected = json.loads(row["blocks_json"])
            gate(c, actor, row["version_id"], export_blocks=selected)
            data = authorized(actor, row["version_id"], export_blocks=selected, selected=selected)
            gate(c, actor, row["version_id"], export_blocks=selected)
        kind = row["format"]
        if kind == "json":
            body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
            media = "application/json"
        elif kind == "markdown":
            lines = ["# " + data["title"], "", "版本：" + data["version_id"], ""]
            for part in data["body_segments"]:
                lines += ["## " + part["block_id"], "", part["text"], "",
                          "段落摘要：" + part["paragraph_digest"]]
                for ref in part["source_refs"]:
                    lines.append("来源：" + ref["label"] + " / " + ref["fragment_id"] + " / " +
                                 ref["locator"]["fragment_sha256"])
                lines.append("")
            body, media = "\n".join(lines).encode("utf-8"), "text/markdown; charset=utf-8"
        else:
            output = io.StringIO(newline="")
            writer = csv.writer(output)
            writer.writerow(["version_id", "block_id", "text", "paragraph_digest", "source_id",
                             "fragment_id", "fragment_sha256", "source_sha256"])
            for part in data["body_segments"]:
                for ref in part["source_refs"]:
                    writer.writerow([_csv_safe(x) for x in (data["version_id"], part["block_id"],
                        part["text"], part["paragraph_digest"], ref["source_id"], ref["fragment_id"],
                        ref["locator"]["fragment_sha256"], ref["locator"]["source_sha256"])])
            body, media = b"\xef\xbb\xbf" + output.getvalue().encode("utf-8"), "text/csv; charset=utf-8"
        return Response(body, media_type=media, headers={"Content-Disposition":
                        f'attachment; filename="maintenance-{row["version_id"]}.{("md" if kind == "markdown" else kind)}"'})

    def revoke(actor, action, key, request_value, row_query, row_params, update_query, update_params, target):
        key_digest, req_digest = hashlib.sha256(key.encode()).hexdigest(), _hash(request_value)
        with db.transaction() as c:
            c.execute("SELECT id FROM actors WHERE id=? AND active=1", (actor,)).fetchone() or _hidden()
            old = c.execute("SELECT request_digest,response_json FROM i34_idempotency "
                            "WHERE actor_id=? AND action=? AND key_digest=?",
                            (actor, action, key_digest)).fetchone()
            if old:
                if old["request_digest"] != req_digest:
                    raise HTTPException(409, "STATE_CONFLICT")
                return json.loads(old["response_json"])
            row = c.execute(row_query, row_params).fetchone()
            if not row or row["revision"] != request_value[-2]:
                raise HTTPException(409, "STATE_CONFLICT")
            c.execute(update_query, update_params)
            result = {"revision": row["revision"] + 1, "revoked": True}
            c.execute("INSERT INTO i34_idempotency VALUES (?,?,?,?,?)",
                      (actor, action, key_digest, req_digest, json.dumps(result)))
            c.execute("INSERT INTO i34_audit(actor_id,action,target_id,at) VALUES (?,?,?,?)",
                      (actor, action, target, _stamp()))
            return result

    @app.post(prefix + "/internal/blocks/{block_id}/rights/{use_code}/revoke")
    def revoke_block(block_id: str, use_code: str, payload: RevokeRequest, request: Request):
        actor = subject(request, True)
        if actor != "manager" or block_id not in H3_BLOCKS or use_code not in USE_CODES:
            _hidden()
        return revoke(actor, "block.revoke", payload.idempotency_key,
                      [block_id, use_code, payload.expected_revision, payload.reason],
                      "SELECT revision FROM g23_rights WHERE source_id=? AND block_id=? AND use_code=? FOR UPDATE",
                      (H3_SOURCE, block_id, use_code),
                      "UPDATE g23_rights SET decision='revoke',revision=revision+1 WHERE source_id=? AND block_id=? AND use_code=?",
                      (H3_SOURCE, block_id, use_code), block_id + ":" + use_code)

    @app.post(prefix + "/internal/sources/{source_id}/revoke")
    def revoke_source(source_id: str, payload: RevokeRequest, request: Request):
        actor = subject(request, True)
        if actor != "manager" or source_id not in (H3_SOURCE, NIST):
            _hidden()
        return revoke(actor, "source.revoke", payload.idempotency_key,
                      [source_id, payload.expected_revision, payload.reason],
                      "SELECT revision FROM g23_source_versions WHERE source_id=? FOR UPDATE", (source_id,),
                      "UPDATE g23_source_versions SET active=0,revision=revision+1 WHERE source_id=?",
                      (source_id,), source_id)
