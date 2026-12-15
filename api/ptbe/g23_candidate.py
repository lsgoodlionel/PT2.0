"""Test-only G23 projection. No product registration or publication writes."""

import hashlib
import json
import secrets
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field


CASE = "g23-maintenance-review"
CONCEPT = "test.r29.g3.maintenance"
DRAFT = "project-original:R29-8:maintenance:v0.1"
NIST = "NIST-MANUFACTURING-MACHINERY-MAINTENANCE"
VERSION = "16b40723bf3fee1244c06be304ca3423da92dc8595bf0d7cbfa08035e44b9624"
NIST_VERSION = "425519d22c73947806d377106523ec7b09a81afc9a0de6da1b164f4ee50caedb"
MAPPING = "f97637afc2c07cb0086ebbc0b5fba000154cdbb585c2a6fc055e56557c049401"
RECEIPT = "0bacc0c99230bdf720157ae5ca7005d10c8ee9ad02e449e1a69e035bcbbdd3d6"
USES = ("public_display", "adaptation", "excerpt", "link", "export")
PARAGRAPHS = {"R29-8-C1": "550c7f38427d7ff890422ba2e6251e56fcd78045c191430fa79acc6f0ff1727b",
              "R29-8-C2": "36402e44ee3d751cb111a75dd6bf0550a9bb77d6d2f7d3bc11df2ba4344277b7"}


def install_g23_schema(db):
    """Explicit, unnumbered installation in a disposable PostgreSQL database."""
    with db.transaction() as c:
        c.execute("CREATE TABLE g23_rights (source_id TEXT NOT NULL, block_id TEXT NOT NULL, version_digest TEXT NOT NULL,"
                  "use_code TEXT NOT NULL, decision TEXT NOT NULL CHECK(decision IN ('allow','revoke')),"
                  "expires_at TEXT NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY(source_id,block_id,use_code))")
        c.execute("CREATE TABLE g23_source_versions (source_id TEXT PRIMARY KEY,version_digest TEXT NOT NULL,"
                  "active INTEGER NOT NULL CHECK(active IN (0,1)),revision INTEGER NOT NULL)")
        c.execute("CREATE TABLE g23_processing_rights (case_id TEXT NOT NULL,source_id TEXT NOT NULL,"
                  "model_id TEXT NOT NULL,use_code TEXT NOT NULL,version_digest TEXT NOT NULL,"
                  "decision TEXT NOT NULL CHECK(decision IN ('allow','revoke')),expires_at TEXT NOT NULL,"
                  "authority_ref TEXT NOT NULL,PRIMARY KEY(case_id,source_id,model_id,use_code))")
        c.execute("CREATE TABLE g23_reader_grants (actor_id TEXT PRIMARY KEY REFERENCES actors(id),"
                  "expires_at TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0)")
        c.execute("CREATE TABLE g23_exports (export_id TEXT PRIMARY KEY, actor_id TEXT NOT NULL REFERENCES actors(id),"
                  "concept_id TEXT NOT NULL, version_digest TEXT NOT NULL, blocks_json TEXT NOT NULL,"
                  "key_digest TEXT NOT NULL,request_digest TEXT NOT NULL, UNIQUE(actor_id,key_digest))")
        c.execute("CREATE TABLE g23_idempotency (actor_id TEXT NOT NULL, action TEXT NOT NULL, key_digest TEXT NOT NULL,"
                  "request_digest TEXT NOT NULL, response_json TEXT NOT NULL,"
                  "PRIMARY KEY(actor_id,action,key_digest))")
        c.execute("CREATE TABLE g23_audit (id BIGSERIAL PRIMARY KEY, actor_id TEXT NOT NULL,"
                  "action TEXT NOT NULL,target_id TEXT NOT NULL,at TEXT NOT NULL)")


def _hidden():
    raise HTTPException(404, "RESOURCE_NOT_FOUND")


def _stamp():
    return datetime.now(timezone.utc).isoformat()


def _active(value):
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.tzinfo is not None and dt > datetime.now(timezone.utc)
    except (AttributeError, ValueError):
        return False


def _read_exact(path, digest):
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise HTTPException(503, "AUTHORITY_UNAVAILABLE") from exc
    if hashlib.sha256(raw).hexdigest() != digest:
        raise HTTPException(503, "AUTHORITY_UNAVAILABLE")
    return raw


class CreateExport(BaseModel):
    concept_id: str
    expected_version_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    block_ids: list[str] | None = None


class RevokeRight(BaseModel):
    expected_revision: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=500)
    idempotency_key: str = Field(min_length=1, max_length=200)


def mount_g23(app, db, sessions, *, draft_path, receipt_path, mapping_path):
    """Routes are mounted only by the isolated G23 entrypoint."""
    prefix = "/api/v1/g23"

    def subject(request, write=False):
        actor = sessions.resolve_subject(request)
        if not actor:
            raise HTTPException(401, "AUTH_REQUIRED")
        if write and not sessions.verify_write(request, actor):
            raise HTTPException(403, "ACCESS_DENIED")
        return actor

    def input_data():
        draft = _read_exact(draft_path, VERSION).decode("utf-8")
        receipt = json.loads(_read_exact(receipt_path, RECEIPT))
        mapping = json.loads(_read_exact(mapping_path, MAPPING))
        parts = draft.strip().split("\n\n")
        if len(parts) != 2 or len(receipt.get("paragraphs", [])) != 2 or len(mapping.get("blocks", [])) != 2:
            raise HTTPException(503, "AUTHORITY_UNAVAILABLE")
        for index, block in enumerate(mapping["blocks"]):
            if (block["block_id"] not in PARAGRAPHS or
                    block["block_sha256"] != PARAGRAPHS[block["block_id"]] or
                    receipt["paragraphs"][index]["sha256"] != PARAGRAPHS[block["block_id"]] or
                    hashlib.sha256(parts[index].encode()).hexdigest() != PARAGRAPHS[block["block_id"]]):
                raise HTTPException(503, "AUTHORITY_UNAVAILABLE")
        return parts, receipt, mapping

    def gate(c, actor, *, export=False, blocks=None):
        grant = c.execute("SELECT expires_at,revoked FROM g23_reader_grants WHERE actor_id=?", (actor,)).fetchone()
        if not grant or grant["revoked"] or not _active(grant["expires_at"]):
            _hidden()
        case = c.execute("SELECT state,digest_sha256,round FROM r29b2_cases WHERE id=?", (CASE,)).fetchone()
        if not case or case["state"] != "approved_internal" or case["digest_sha256"] != VERSION:
            _hidden()
        final = c.execute("SELECT verdict,digest_sha256 FROM r29b2_finals WHERE case_id=? AND round=?",
                          (CASE, case["round"])).fetchone()
        if not final or final["verdict"] != "approve" or final["digest_sha256"] != VERSION:
            _hidden()
        versions = {DRAFT: VERSION, NIST: NIST_VERSION}
        # Other candidates share this table and carry their own source sets.
        sources = c.execute(
            "SELECT source_id,version_digest,active FROM g23_source_versions WHERE source_id IN (?,?)",
            (DRAFT, NIST),
        ).fetchall()
        if {(r["source_id"], r["version_digest"]) for r in sources if r["active"]} != set(versions.items()):
            _hidden()
        rows = c.execute("SELECT source_id,block_id,version_digest,use_code,decision,expires_at FROM g23_rights").fetchall()
        current = {(r["source_id"], r["block_id"], r["use_code"]) for r in rows
                   if r["version_digest"] == versions.get(r["source_id"]) and
                   r["decision"] == "allow" and _active(r["expires_at"])}
        required = {(DRAFT, block, use) for block in PARAGRAPHS
                    for use in ("public_display", "excerpt", "link")}
        required.update({(NIST, "*", use) for use in ("public_display", "excerpt", "link")})
        if export:
            required.update({(DRAFT, block, "export") for block in blocks})
            required.add((NIST, "*", "export"))
        if not required.issubset(current):
            _hidden()
        return current

    def projection(parts, receipt, mapping, rights):
        segments = []
        for part, block in zip(parts, mapping["blocks"]):
            refs = []
            for ref in block["references"]:
                refs.append({"source_id": NIST, "label": "NIST 制造设备维护资料",
                             "fragment_id": ref["fragment_id"], "source_version": ref["source_version"],
                             "locator": {"fragment_sha256": ref["fragment_sha256"],
                                         "source_sha256": ref["source_sha256"]},
                             "url": receipt["source_url"],
                             "use_status": {"link": "allowed_test_only", "excerpt": "allowed_test_only",
                                            "export": "allowed_test_only" if (
                                                (DRAFT, block["block_id"], "export") in rights and
                                                (NIST, "*", "export") in rights) else "revoked_test_only"}})
            segments.append({"block_id": block["block_id"], "text": part,
                             "paragraph_digest": block["block_sha256"], "source_refs": refs})
        return {"concept_id": CONCEPT, "version_digest": VERSION, "title": mapping["topic"]["title"],
                "visible_summary": "设备维护方式及策略评价范围的内部测试稿。",
                "body_segments": segments,
                "entries": [{"entry_code": x["entry_code"], "title": x["title"]} for x in mapping["entries"]],
                "synthetic_internal_preview": True, "published": False}

    def authorized(actor):
        with db.connection() as c:
            gate(c, actor)
            parts, receipt, mapping = input_data()
            rights = gate(c, actor)
            return projection(parts, receipt, mapping, rights), mapping

    @app.get(prefix + "/entries")
    def entries(request: Request):
        data, mapping = authorized(subject(request))
        return {"items": [{"entry_code": x["entry_code"], "title": x["title"],
                           "breadcrumb": x["breadcrumb"], "topic_id": CONCEPT} for x in mapping["entries"]],
                "next_cursor": None}

    @app.get(prefix + "/entries/{entry_code}")
    def entry(entry_code: str, request: Request):
        _, mapping = authorized(subject(request))
        for x in mapping["entries"]:
            if x["entry_code"] == entry_code:
                return {"entry_code": entry_code, "title": x["title"], "breadcrumb": x["breadcrumb"],
                        "topic_id": CONCEPT, "association": "candidate_navigation_only"}
        _hidden()

    @app.get(prefix + "/entries/{entry_code}/concepts")
    def entry_concepts(entry_code: str, request: Request):
        data, mapping = authorized(subject(request))
        if entry_code not in {x["entry_code"] for x in mapping["entries"]}:
            _hidden()
        return {"items": [{k: data[k] for k in ("concept_id", "version_digest", "title", "visible_summary")}],
                "next_cursor": None}

    @app.get(prefix + "/concepts/{concept_id}")
    def concept(concept_id: str, request: Request):
        data, _ = authorized(subject(request))
        if concept_id != CONCEPT:
            _hidden()
        return data

    @app.post(prefix + "/exports")
    def create_export(payload: CreateExport, request: Request):
        actor = subject(request, True)
        key = request.headers.get("Idempotency-Key", "")
        if not key or len(key) > 200:
            raise HTTPException(422, "VALIDATION_FAILED")
        if payload.concept_id != CONCEPT:
            _hidden()
        if payload.expected_version_digest != VERSION:
            raise HTTPException(409, "STATE_CONFLICT")
        blocks = sorted(PARAGRAPHS) if payload.block_ids is None else sorted(set(payload.block_ids))
        if not blocks or len(blocks) != len(payload.block_ids or blocks) or any(x not in PARAGRAPHS for x in blocks):
            raise HTTPException(422, "VALIDATION_FAILED")
        with db.transaction() as c:
            gate(c, actor, export=True, blocks=blocks)
            input_data()
            key_digest = hashlib.sha256(key.encode()).hexdigest()
            req_digest = hashlib.sha256(json.dumps([payload.concept_id, payload.expected_version_digest, blocks]).encode()).hexdigest()
            old = c.execute("SELECT export_id,request_digest FROM g23_exports WHERE actor_id=? AND key_digest=?",
                            (actor, key_digest)).fetchone()
            if old and old["request_digest"] != req_digest:
                raise HTTPException(409, "STATE_CONFLICT")
            export_id = old["export_id"] if old else secrets.token_urlsafe(24)
            if not old:
                c.execute("INSERT INTO g23_exports VALUES (?,?,?,?,?,?,?)",
                          (export_id, actor, CONCEPT, VERSION, json.dumps(blocks), key_digest, req_digest))
                c.execute("INSERT INTO g23_audit(actor_id,action,target_id,at) VALUES (?,?,?,?)",
                          (actor, "export.create", export_id, _stamp()))
            gate(c, actor, export=True, blocks=blocks)
        return {"export_id": export_id, "download_path": prefix + "/exports/" + export_id + "/download",
                "version_digest": VERSION}

    @app.get(prefix + "/exports/{export_id}/download")
    def download(export_id: str, request: Request):
        actor = subject(request)
        with db.connection() as c:
            row = c.execute("SELECT actor_id,concept_id,version_digest,blocks_json FROM g23_exports WHERE export_id=?",
                            (export_id,)).fetchone()
            if not row or row["actor_id"] != actor or row["concept_id"] != CONCEPT or row["version_digest"] != VERSION:
                _hidden()
            blocks = json.loads(row["blocks_json"])
            gate(c, actor, export=True, blocks=blocks)
            data, _ = authorized(actor)
            data["body_segments"] = [x for x in data["body_segments"] if x["block_id"] in blocks]
            gate(c, actor, export=True, blocks=blocks)
        return JSONResponse(data, headers={"Content-Disposition": 'attachment; filename="g23-maintenance.json"'})

    def revoke_right(source_id, block_id, use_code, payload, request):
        actor = subject(request, True)
        if actor != "manager" or use_code not in USES or (
                source_id == DRAFT and block_id not in PARAGRAPHS) or (
                source_id == NIST and block_id != "*") or source_id not in (DRAFT, NIST):
            _hidden()
        key = hashlib.sha256(payload.idempotency_key.encode()).hexdigest()
        req = hashlib.sha256(json.dumps([source_id, block_id, use_code, payload.expected_revision,
                                         payload.reason]).encode()).hexdigest()
        with db.transaction() as c:
            c.execute("SELECT id FROM actors WHERE id=? AND active=1", (actor,)).fetchone() or _hidden()
            old = c.execute("SELECT request_digest,response_json FROM g23_idempotency WHERE actor_id=? AND action=? AND key_digest=?",
                            (actor, "rights.revoke", key)).fetchone()
            if old:
                if old["request_digest"] != req:
                    raise HTTPException(409, "STATE_CONFLICT")
                return json.loads(old["response_json"])
            row = c.execute("SELECT revision FROM g23_rights WHERE source_id=? AND block_id=? AND use_code=? FOR UPDATE",
                            (source_id, block_id, use_code)).fetchone()
            if not row or row["revision"] != payload.expected_revision:
                raise HTTPException(409, "STATE_CONFLICT")
            c.execute("UPDATE g23_rights SET decision='revoke',revision=revision+1 WHERE source_id=? AND block_id=? AND use_code=?",
                      (source_id, block_id, use_code))
            result = {"revision": row["revision"] + 1, "revoked": True}
            c.execute("INSERT INTO g23_idempotency VALUES (?,?,?,?,?)",
                      (actor, "rights.revoke", key, req, json.dumps(result)))
            c.execute("INSERT INTO g23_audit(actor_id,action,target_id,at) VALUES (?,?,?,?)",
                      (actor, "rights.revoke", source_id + ":" + block_id + ":" + use_code, _stamp()))
            return result

    @app.post(prefix + "/internal/blocks/{block_id}/rights/{use_code}/revoke")
    def revoke_block(block_id: str, use_code: str, payload: RevokeRight, request: Request):
        return revoke_right(DRAFT, block_id, use_code, payload, request)

    @app.post(prefix + "/internal/sources/{source_id}/rights/{use_code}/revoke")
    def revoke_source_use(source_id: str, use_code: str, payload: RevokeRight, request: Request):
        return revoke_right(source_id, "*", use_code, payload, request)

    @app.post(prefix + "/internal/sources/{source_id}/revoke")
    def revoke_source(source_id: str, payload: RevokeRight, request: Request):
        actor = subject(request, True)
        if actor != "manager" or source_id not in (DRAFT, NIST):
            _hidden()
        key = hashlib.sha256(payload.idempotency_key.encode()).hexdigest()
        req = hashlib.sha256(json.dumps([source_id, payload.expected_revision, payload.reason]).encode()).hexdigest()
        with db.transaction() as c:
            c.execute("SELECT id FROM actors WHERE id=? AND active=1", (actor,)).fetchone() or _hidden()
            old = c.execute("SELECT request_digest,response_json FROM g23_idempotency WHERE actor_id=? AND action=? AND key_digest=?",
                            (actor, "source.revoke", key)).fetchone()
            if old:
                if old["request_digest"] != req:
                    raise HTTPException(409, "STATE_CONFLICT")
                return json.loads(old["response_json"])
            row = c.execute("SELECT revision FROM g23_source_versions WHERE source_id=? FOR UPDATE", (source_id,)).fetchone()
            if not row or row["revision"] != payload.expected_revision:
                raise HTTPException(409, "STATE_CONFLICT")
            c.execute("UPDATE g23_source_versions SET active=0,revision=revision+1 WHERE source_id=?", (source_id,))
            result = {"revision": row["revision"] + 1, "revoked": True}
            c.execute("INSERT INTO g23_idempotency VALUES (?,?,?,?,?)",
                      (actor, "source.revoke", key, req, json.dumps(result)))
            c.execute("INSERT INTO g23_audit(actor_id,action,target_id,at) VALUES (?,?,?,?)",
                      (actor, "source.revoke", source_id, _stamp()))
            return result
