"""Named-reader, fixed-revision personal-tree branch snapshots."""
import hashlib
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .domain import can_read, new_id, now, valid_until
from .personal_tree_api import TreeNode, canonical, digest


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ShareCreate(Strict):
    expected_version: int = Field(ge=1)
    branch_root_id: str = Field(min_length=1, max_length=100)
    recipient_account_id: str = Field(min_length=1, max_length=100)
    allow_copy: bool = False
    allow_export: bool = False
    expires_at: Optional[str] = None

    @field_validator("expires_at")
    @classmethod
    def future_expiry(cls, value):
        if value is not None and not valid_until(value):
            raise ValueError("分享期限须为未来的带时区时间")
        return value


class ShareGrant(Strict):
    share_id: str
    tree_id: str
    tree_version: int
    branch_root_id: str
    recipient_account_id: str
    snapshot_sha256: str
    allow_view: bool = True
    allow_copy: bool
    allow_export: bool
    revoked: bool
    expires_at: Optional[str]


class ShareNode(Strict):
    id: str
    parent_id: Optional[str]
    title: str
    sort_key: int
    concept_id: Optional[str]
    snapshot_revision_id: Optional[str]
    reference_unavailable: bool


class ShareView(Strict):
    schema_version: int = 1
    share_id: str
    tree_version: int
    branch_root_id: str
    allow_view: bool = True
    allow_copy: bool
    allow_export: bool
    expires_at: Optional[str]
    nodes: list[ShareNode]


class ShareCopy(Strict):
    tree_id: str
    root_node_id: str
    version: int = 1


class Revoked(Strict):
    share_id: str
    revoked: bool = True


class ReceiveCodeRequest(Strict):
    label: str = Field(min_length=1, max_length=40)

    @field_validator("label")
    @classmethod
    def no_email(cls, value):
        if "@" in value or not value.strip():
            raise ValueError("使用不含邮箱的读者标签")
        return value.strip()


class ReceiveCodeView(Strict):
    receive_code: str
    label: str
    expires_at: str


class InviteByCode(Strict):
    expected_version: int = Field(ge=1)
    branch_root_id: str = Field(min_length=1, max_length=100)
    receive_code: str = Field(min_length=20, max_length=100)
    allow_copy: bool = False
    allow_export: bool = False
    expires_at: Optional[str] = None

    @field_validator("expires_at")
    @classmethod
    def future_expiry(cls, value):
        if value is not None and not valid_until(value):
            raise ValueError("分享期限须为未来的带时区时间")
        return value


class AuthorPreview(Strict):
    schema_version: int = 1
    tree_version: int
    branch_root_id: str
    recipient_label: str
    allow_view: bool = True
    allow_copy: bool
    allow_export: bool
    expires_at: Optional[str]
    nodes: list[ShareNode]


class AuthorInvite(Strict):
    share_id: str
    tree_id: str
    tree_version: int
    branch_root_id: str
    recipient_label: str
    allow_view: bool = True
    allow_copy: bool
    allow_export: bool
    revoked: bool = False
    expires_at: Optional[str]


class AuthorShareItem(Strict):
    share_id: str
    tree_version: int
    branch_root_id: str
    branch_title: str
    recipient_label: str
    allow_view: bool = True
    allow_copy: bool
    allow_export: bool
    revoked: bool
    expired: bool
    expires_at: Optional[str]
    created_at: str


class AuthorShareList(Strict):
    items: list[AuthorShareItem]
    next_cursor: Optional[str]


class ExistingAuthorPreview(AuthorPreview):
    share_id: str
    revoked: bool
    expired: bool


class CopyOrigin(Strict):
    origin_kind: str
    copied_at: str


def selected_branch(document, branch_root_id):
    by_id = {node["id"]: node for node in document["nodes"]}
    if branch_root_id not in by_id:
        return None
    selected = {branch_root_id}
    changed = True
    while changed:
        before = len(selected)
        selected.update(node["id"] for node in document["nodes"] if node["parent_id"] in selected)
        changed = len(selected) != before
    return [by_id[branch_root_id]] + [node for node in document["nodes"]
                                      if node["id"] in selected and node["id"] != branch_root_id]


def register_share_routes(app, database, actor, verify_csrf, ApiError):
    code_ttl_minutes = int(os.environ.get("PTBE_SHARE_RECEIVE_CODE_TTL_MINUTES", "30"))
    if not 5 <= code_ttl_minutes <= 1440:
        raise RuntimeError("PTBE_SHARE_RECEIVE_CODE_TTL_MINUTES must be between 5 and 1440")

    def cookie_actor(request: Request, subject=Depends(actor)):
        if subject["_auth_method"] != "cookie":
            raise ApiError(403, "ACCESS_DENIED", "需要会话登录")
        verify_csrf(request, subject)
        return subject

    def write_actor(request: Request, key: str = Header(alias="Idempotency-Key"),
                    subject=Depends(actor)):
        if subject["_auth_method"] != "cookie":
            raise ApiError(403, "ACCESS_DENIED", "需要会话登录")
        verify_csrf(request, subject)
        if not key or len(key) > 200:
            raise ApiError(422, "VALIDATION_FAILED", "无效的幂等键")
        return subject, key

    def remember(conn, subject, action, key, request_digest, response):
        conn.execute("INSERT INTO idempotency(actor_id,action,key,request_hash,response_json) "
                     "VALUES (?,?,?,?,?)", (subject["id"], action, key, request_digest, canonical(response)))

    def prior(conn, subject, action, key, request_digest):
        row = conn.execute("SELECT request_hash,response_json FROM idempotency "
                           "WHERE actor_id=? AND action=? AND key=?",
                           (subject["id"], action, key)).fetchone()
        if row and row["request_hash"] != request_digest:
            raise ApiError(409, "IDEMPOTENCY_KEY_REUSED", "幂等键已用于其他请求")
        return json.loads(row["response_json"]) if row else None

    def share_row(conn, share_id, subject, permission="view", lock=False):
        sql = "SELECT * FROM personal_tree_shares WHERE id=? AND recipient_id=? AND revoked_at IS NULL"
        if lock and database.postgres:
            sql += " FOR UPDATE"
        row = conn.execute(sql, (share_id, subject["id"])).fetchone()
        if (not row or not valid_until(row["expires_at"]) or
                (permission == "copy" and not row["allow_copy"]) or
                (permission == "export" and not row["allow_export"])):
            raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        owner = conn.execute("SELECT active FROM actors WHERE id=?", (row["owner_id"],)).fetchone()
        recipient = conn.execute("SELECT a.active,ac.email_verified_at FROM actors a JOIN accounts ac "
                                 "ON ac.actor_id=a.id WHERE a.id=?", (row["recipient_id"],)).fetchone()
        if not owner or not owner["active"] or not recipient or not recipient["active"] or not recipient["email_verified_at"]:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        return row

    def projection(conn, row, subject):
        nodes = []
        for node in json.loads(row["snapshot_json"])["nodes"]:
            concept_id = node["concept_id"]
            revision_id = node["snapshot_revision_id"]
            unavailable = bool(node["had_reference"])
            if concept_id:
                concept = conn.execute("SELECT * FROM concepts WHERE id=?", (concept_id,)).fetchone()
                if concept and can_read(conn, subject, concept) and concept["published_revision_id"] == revision_id:
                    unavailable = False
                else:
                    concept_id, revision_id = None, None
            nodes.append({"id": node["id"], "parent_id": node["parent_id"],
                          "title": node["title"], "sort_key": node["sort_key"],
                          "concept_id": concept_id, "snapshot_revision_id": revision_id,
                          "reference_unavailable": unavailable})
        return {"schema_version": 1, "share_id": row["id"], "tree_version": row["tree_version"],
                "branch_root_id": row["branch_root_id"], "allow_view": True,
                "allow_copy": bool(row["allow_copy"]), "allow_export": bool(row["allow_export"]),
                "expires_at": row["expires_at"],
                "nodes": nodes}

    def owned_tree(conn, tree_id, subject, lock=False):
        row = conn.execute("SELECT * FROM personal_trees WHERE id=? AND owner_id=?" +
                           (" FOR UPDATE" if lock and database.postgres else ""),
                           (tree_id, subject["id"])).fetchone()
        if not row:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        return row

    def branch_snapshot(conn, tree, expected_version, branch_root_id, subject):
        if tree["current_version"] != expected_version:
            raise ApiError(409, "TREE_VERSION_CONFLICT", "个人树版本已更新", str(tree["current_version"]))
        revision = conn.execute("SELECT document_json FROM personal_tree_revisions WHERE tree_id=? AND version=?",
                                (tree["id"], expected_version)).fetchone()
        branch = selected_branch(json.loads(revision["document_json"]), branch_root_id)
        if branch is None:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        snapshot_nodes = []
        for node in branch:
            concept_id = node["concept_id"]
            revision_id = None
            if concept_id:
                concept = conn.execute("SELECT * FROM concepts WHERE id=?", (concept_id,)).fetchone()
                if concept and can_read(conn, subject, concept):
                    revision_id = concept["published_revision_id"]
                else:
                    concept_id = None
            snapshot_nodes.append({"id": node["id"],
                                   "parent_id": None if node["id"] == branch_root_id else node["parent_id"],
                                   "title": node["title"], "sort_key": node["sort_key"],
                                   "concept_id": concept_id, "snapshot_revision_id": revision_id,
                                   "had_reference": bool(node["concept_id"])})
        return {"nodes": snapshot_nodes}

    @app.post("/api/v1/personal-trees/{tree_id}/shares", response_model=ShareGrant, status_code=201)
    def create_share(tree_id: str, payload: ShareCreate, credentials=Depends(write_actor)):
        if os.environ.get("APP_ENV", "").lower() == "production":
            raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        subject, key = credentials
        action = "personal_tree_share_create:" + tree_id
        request_digest = digest(payload.model_dump())
        with database.transaction() as conn:
            tree = owned_tree(conn, tree_id, subject, lock=True)
            old = prior(conn, subject, action, key, request_digest)
            if old is not None:
                return old
            recipient = conn.execute("SELECT a.active,ac.email_verified_at FROM actors a JOIN accounts ac "
                                     "ON ac.actor_id=a.id WHERE a.id=?", (payload.recipient_account_id,)).fetchone()
            if (payload.recipient_account_id == subject["id"] or not recipient or
                    not recipient["active"] or not recipient["email_verified_at"]):
                raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
            snapshot = branch_snapshot(conn, tree, payload.expected_version, payload.branch_root_id, subject)
            share_id, at = new_id(), now()
            conn.execute("INSERT INTO personal_tree_shares VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL,?)",
                         (share_id, subject["id"], payload.recipient_account_id, tree_id,
                          payload.expected_version, payload.branch_root_id, canonical(snapshot), digest(snapshot),
                          int(payload.allow_copy), int(payload.allow_export), at, payload.expires_at))
            conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                         (subject["id"], "personal_tree_share_create", share_id, "ok", at))
            response = {"share_id": share_id, "tree_id": tree_id, "tree_version": payload.expected_version,
                        "branch_root_id": payload.branch_root_id, "recipient_account_id": payload.recipient_account_id,
                        "snapshot_sha256": digest(snapshot), "allow_view": True,
                        "allow_copy": payload.allow_copy, "allow_export": payload.allow_export,
                        "revoked": False, "expires_at": payload.expires_at}
            remember(conn, subject, action, key, request_digest, response)
            return response

    @app.get("/api/v1/personal-tree-shares/{share_id}", response_model=ShareView)
    def read_share(share_id: str, subject=Depends(actor)):
        with database.transaction() as conn:
            return projection(conn, share_row(conn, share_id, subject, lock=True), subject)

    @app.get("/api/v1/personal-tree-shares/{share_id}/export", response_model=ShareView)
    def export_share(share_id: str, subject=Depends(actor)):
        with database.transaction() as conn:
            row = share_row(conn, share_id, subject, "export", lock=True)
            response = projection(conn, row, subject)
            conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                         (subject["id"], "personal_tree_share_export", share_id, "ok", now()))
            return response

    @app.post("/api/v1/personal-tree-shares/{share_id}/copy", response_model=ShareCopy, status_code=201)
    def copy_share(share_id: str, credentials=Depends(write_actor)):
        subject, key = credentials
        action = "personal_tree_share_copy:" + share_id
        with database.transaction() as conn:
            row = share_row(conn, share_id, subject, "copy", lock=True)
            old = prior(conn, subject, action, key, digest({"share_id": share_id}))
            if old is not None:
                return old
            view = projection(conn, row, subject)
            nodes = [TreeNode(id=node["id"], parent_id=node["parent_id"], title=node["title"],
                              sort_key=node["sort_key"], concept_id=node["concept_id"]).model_dump()
                     for node in view["nodes"]]
            tree_id, at = new_id(), now()
            conn.execute("INSERT INTO personal_trees VALUES (?,?,?,?,?,?,?)",
                         (tree_id, subject["id"], nodes[0]["title"], row["branch_root_id"], 1, at, at))
            document = {"nodes": nodes}
            conn.execute("INSERT INTO personal_tree_revisions VALUES (?,?,?,?,?,?)",
                         (tree_id, 1, canonical(document), digest(document), subject["id"], at))
            conn.execute("INSERT INTO personal_tree_revision_metadata VALUES (?,?,?,?,?,?)",
                         (tree_id, 1, nodes[0]["title"], "create", None, None))
            conn.execute("INSERT INTO personal_tree_copy_provenance VALUES (?,?,?)",
                         (tree_id, share_id, at))
            conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                         (subject["id"], "personal_tree_share_copy", share_id, "ok", at))
            response = {"tree_id": tree_id, "root_node_id": row["branch_root_id"], "version": 1}
            remember(conn, subject, action, key, digest({"share_id": share_id}), response)
            return response

    @app.get("/api/v1/personal-trees/{tree_id}/copy-origin", response_model=CopyOrigin)
    def copy_origin(tree_id: str, subject=Depends(actor)):
        with database.connection() as conn:
            tree = conn.execute("SELECT owner_id FROM personal_trees WHERE id=? AND owner_id=?",
                                (tree_id, subject["id"])).fetchone()
            if not tree:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
            row = conn.execute("SELECT copied_at FROM personal_tree_copy_provenance WHERE copied_tree_id=?",
                               (tree_id,)).fetchone()
            if not row:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
            return {"origin_kind": "shared_snapshot", "copied_at": row["copied_at"]}

    @app.post("/api/v1/personal-tree-shares/{share_id}/revoke", response_model=Revoked)
    def revoke_share(share_id: str, credentials=Depends(write_actor)):
        subject, key = credentials
        action = "personal_tree_share_revoke:" + share_id
        with database.transaction() as conn:
            row = conn.execute("SELECT * FROM personal_tree_shares WHERE id=? AND owner_id=?" +
                               (" FOR UPDATE" if database.postgres else ""),
                               (share_id, subject["id"])).fetchone()
            if not row:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
            old = prior(conn, subject, action, key, digest({"share_id": share_id}))
            if old is not None:
                return old
            if row["revoked_at"] is None:
                at = now()
                conn.execute("UPDATE personal_tree_shares SET revoked_at=? WHERE id=?", (at, share_id))
                conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                             (subject["id"], "personal_tree_share_revoke", share_id, "ok", at))
            response = {"share_id": share_id, "revoked": True}
            remember(conn, subject, action, key, digest({"share_id": share_id}), response)
            return response

    def recipient_by_code(conn, receive_code, owner_id, lock=False):
        code_hash = hashlib.sha256(receive_code.encode()).hexdigest()
        sql = ("SELECT c.*,a.active,ac.email_verified_at FROM personal_tree_receive_codes c "
               "JOIN actors a ON a.id=c.actor_id JOIN accounts ac ON ac.actor_id=c.actor_id "
               "WHERE c.code_hash=?")
        if lock and database.postgres:
            sql += " FOR UPDATE OF c"
        row = conn.execute(sql, (code_hash,)).fetchone()
        if (not row or row["actor_id"] == owner_id or not row["active"] or
                not row["email_verified_at"] or row["consumed_at"] or not valid_until(row["expires_at"])):
            raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        return row, code_hash

    def recipient_actor(conn, recipient_id):
        row = conn.execute("SELECT a.*,ac.email_verified_at FROM actors a JOIN accounts ac "
                           "ON ac.actor_id=a.id WHERE a.id=?", (recipient_id,)).fetchone()
        if not row:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        result = dict(row)
        if not result["email_verified_at"]:
            result["active"] = 0
        return result

    @app.post("/api/v1/personal-tree-receive-codes", response_model=ReceiveCodeView, status_code=201)
    def issue_receive_code(payload: ReceiveCodeRequest, subject=Depends(cookie_actor)):
        code = secrets.token_urlsafe(32)
        code_hash = hashlib.sha256(code.encode()).hexdigest()
        expires_at = (datetime.now(timezone.utc) + timedelta(minutes=code_ttl_minutes)).isoformat().replace("+00:00", "Z")
        with database.transaction() as conn:
            conn.execute("INSERT INTO personal_tree_receive_codes(actor_id,code_hash,label,expires_at,consumed_at) "
                         "VALUES (?,?,?,?,NULL) ON CONFLICT(actor_id) DO UPDATE SET "
                         "code_hash=excluded.code_hash,label=excluded.label,expires_at=excluded.expires_at,consumed_at=NULL",
                         (subject["id"], code_hash, payload.label, expires_at))
            conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                         (subject["id"], "personal_tree_receive_code_issue", subject["id"], "ok", now()))
        return {"receive_code": code, "label": payload.label, "expires_at": expires_at}

    @app.post("/api/v1/personal-trees/{tree_id}/shares/preview", response_model=AuthorPreview)
    def preview_invite(tree_id: str, payload: InviteByCode, subject=Depends(cookie_actor)):
        with database.transaction() as conn:
            tree = owned_tree(conn, tree_id, subject)
            recipient, _ = recipient_by_code(conn, payload.receive_code, subject["id"])
            snapshot = branch_snapshot(conn, tree, payload.expected_version, payload.branch_root_id, subject)
            preview_row = {"id": "", "tree_version": payload.expected_version,
                           "branch_root_id": payload.branch_root_id,
                           "allow_copy": payload.allow_copy, "allow_export": payload.allow_export,
                           "expires_at": payload.expires_at,
                           "snapshot_json": canonical(snapshot)}
            projected = projection(conn, preview_row, recipient_actor(conn, recipient["actor_id"]))
            return {"schema_version": 1, "tree_version": payload.expected_version,
                    "branch_root_id": payload.branch_root_id, "recipient_label": recipient["label"],
                    "allow_view": True, "allow_copy": payload.allow_copy,
                    "allow_export": payload.allow_export, "expires_at": payload.expires_at,
                    "nodes": projected["nodes"]}

    @app.post("/api/v1/personal-trees/{tree_id}/shares/by-code", response_model=AuthorInvite, status_code=201)
    def invite_by_code(tree_id: str, payload: InviteByCode, credentials=Depends(write_actor)):
        subject, key = credentials
        action = "personal_tree_share_invite_code:" + tree_id
        request_digest = digest(payload.model_dump())
        with database.transaction() as conn:
            tree = owned_tree(conn, tree_id, subject, lock=True)
            old = prior(conn, subject, action, key, request_digest)
            if old is not None:
                return old
            recipient, code_hash = recipient_by_code(conn, payload.receive_code, subject["id"], lock=True)
            snapshot = branch_snapshot(conn, tree, payload.expected_version, payload.branch_root_id, subject)
            share_id, at = new_id(), now()
            conn.execute("INSERT INTO personal_tree_shares VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL,?)",
                         (share_id, subject["id"], recipient["actor_id"], tree_id,
                          payload.expected_version, payload.branch_root_id, canonical(snapshot), digest(snapshot),
                          int(payload.allow_copy), int(payload.allow_export), at, payload.expires_at))
            conn.execute("INSERT INTO personal_tree_share_receipts VALUES (?,?,?)",
                         (share_id, recipient["label"], code_hash))
            conn.execute("UPDATE personal_tree_receive_codes SET consumed_at=? WHERE actor_id=? AND code_hash=?",
                         (at, recipient["actor_id"], code_hash))
            conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                         (subject["id"], "personal_tree_share_invite_code", share_id, "ok", at))
            response = {"share_id": share_id, "tree_id": tree_id, "tree_version": payload.expected_version,
                        "branch_root_id": payload.branch_root_id, "recipient_label": recipient["label"],
                        "allow_view": True, "allow_copy": payload.allow_copy,
                        "allow_export": payload.allow_export, "revoked": False,
                        "expires_at": payload.expires_at}
            remember(conn, subject, action, key, request_digest, response)
            return response

    @app.get("/api/v1/personal-trees/{tree_id}/shares", response_model=AuthorShareList)
    def list_owned_shares(tree_id: str, limit: int = Query(default=50, ge=1, le=100),
                          cursor: Optional[str] = None, subject=Depends(actor)):
        with database.connection() as conn:
            owned_tree(conn, tree_id, subject)
            params = [tree_id, subject["id"]]
            sql = ("SELECT s.*,r.recipient_label FROM personal_tree_shares s "
                   "LEFT JOIN personal_tree_share_receipts r ON r.share_id=s.id "
                   "WHERE s.tree_id=? AND s.owner_id=?")
            if cursor:
                after = conn.execute("SELECT created_at,id FROM personal_tree_shares "
                                     "WHERE id=? AND tree_id=? AND owner_id=?",
                                     (cursor, tree_id, subject["id"])).fetchone()
                if not after:
                    raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
                sql += " AND (s.created_at<? OR (s.created_at=? AND s.id<?))"
                params.extend([after["created_at"], after["created_at"], after["id"]])
            sql += " ORDER BY s.created_at DESC,s.id DESC LIMIT ?"
            params.append(limit + 1)
            rows = conn.execute(sql, tuple(params)).fetchall()
            items = []
            for row in rows[:limit]:
                branch_title = json.loads(row["snapshot_json"])["nodes"][0]["title"]
                items.append({"share_id": row["id"], "tree_version": row["tree_version"],
                              "branch_root_id": row["branch_root_id"], "branch_title": branch_title,
                              "recipient_label": row["recipient_label"] or "指定读者", "allow_view": True,
                              "allow_copy": bool(row["allow_copy"]), "allow_export": bool(row["allow_export"]),
                              "revoked": row["revoked_at"] is not None,
                              "expired": not valid_until(row["expires_at"]),
                              "expires_at": row["expires_at"], "created_at": row["created_at"]})
            return {"items": items, "next_cursor": items[-1]["share_id"] if len(rows) > limit else None}

    @app.get("/api/v1/personal-tree-shares/{share_id}/owner-preview", response_model=ExistingAuthorPreview)
    def preview_owned_share(share_id: str, subject=Depends(actor)):
        with database.transaction() as conn:
            sql = ("SELECT s.*,r.recipient_label FROM personal_tree_shares s "
                   "LEFT JOIN personal_tree_share_receipts r ON r.share_id=s.id "
                   "WHERE s.id=? AND s.owner_id=?")
            if database.postgres:
                sql += " FOR UPDATE OF s"
            row = conn.execute(sql, (share_id, subject["id"])).fetchone()
            if not row:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
            projected = projection(conn, row, recipient_actor(conn, row["recipient_id"]))
            return {"schema_version": 1, "share_id": share_id, "tree_version": row["tree_version"],
                    "branch_root_id": row["branch_root_id"],
                    "recipient_label": row["recipient_label"] or "指定读者", "allow_view": True,
                    "allow_copy": bool(row["allow_copy"]), "allow_export": bool(row["allow_export"]),
                    "revoked": row["revoked_at"] is not None,
                    "expired": not valid_until(row["expires_at"]), "expires_at": row["expires_at"],
                    "nodes": projected["nodes"]}
