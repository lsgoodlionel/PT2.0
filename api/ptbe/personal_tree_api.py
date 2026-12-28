"""Private personal tree document revisions; sharing is a separate contract."""
import hashlib
import json
from typing import Optional

from fastapi import Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .domain import can_read, new_id, now


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TreeNode(Strict):
    id: str = Field(min_length=1, max_length=100)
    parent_id: Optional[str] = Field(default=None, min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=200)
    note: str = Field(default="", max_length=10000)
    sort_key: int = Field(ge=0)
    concept_id: Optional[str] = Field(default=None, min_length=1, max_length=100)
    reference_unavailable: bool = False
    canvas_x: Optional[float] = None
    canvas_y: Optional[float] = None


class TreeSummary(Strict):
    tree_id: str
    title: str
    revision: int


class TreeCreate(Strict):
    title: str = Field(min_length=1, max_length=200)


class TreeSave(Strict):
    expected_version: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=200)
    nodes: list[TreeNode] = Field(min_length=1, max_length=500)


class ConceptReference(Strict):
    concept_id: str
    revision_id: str
    title: str


class TreeNodeView(TreeNode):
    concept: Optional[ConceptReference] = None


class TreeView(Strict):
    schema_version: int = 1
    tree_id: str
    root_node_id: str
    version: int
    title: str
    nodes: list[TreeNodeView]


class RevisionSummary(Strict):
    version: int
    title: str
    title_is_exact: bool
    content_sha256: str
    created_at: str
    origin_kind: str
    restored_from_version: Optional[int]
    reason: Optional[str]


class RevisionList(Strict):
    items: list[RevisionSummary]
    next_cursor: Optional[int]


class TreeRevisionView(TreeView):
    current_version: int
    title_is_exact: bool
    content_sha256: str
    created_at: str
    origin_kind: str
    restored_from_version: Optional[int]
    reason: Optional[str]


class TreeDiffItem(Strict):
    node_id: str
    kinds: list[str]
    before: Optional[TreeNodeView]
    after: Optional[TreeNodeView]


class TreeDiffView(Strict):
    tree_id: str
    from_version: int
    to_version: int
    current_version: int
    changes: list[TreeDiffItem]


class TreeRestore(Strict):
    expected_version: int = Field(ge=1)
    source_version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def non_blank_reason(cls, value):
        if not value.strip():
            raise ValueError("恢复理由不能为空")
        return value.strip()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def validate_nodes(nodes, root_id, error):
    by_id = {item["id"]: item for item in nodes}
    if len(by_id) != len(nodes) or root_id not in by_id or by_id[root_id]["parent_id"] is not None:
        raise error(422, "TREE_STRUCTURE_INVALID", "树节点结构无效")
    roots = [item for item in nodes if item["parent_id"] is None]
    if len(roots) != 1 or roots[0]["id"] != root_id:
        raise error(422, "TREE_STRUCTURE_INVALID", "树节点结构无效")
    sibling_slots = set()
    for item in nodes:
        parent = item["parent_id"]
        if item["id"] != root_id and (parent not in by_id or parent == item["id"]):
            raise error(422, "TREE_STRUCTURE_INVALID", "树节点结构无效")
        slot = (parent, item["sort_key"])
        if slot in sibling_slots:
            raise error(422, "TREE_STRUCTURE_INVALID", "同级排序冲突")
        sibling_slots.add(slot)
        seen = {item["id"]}
        while parent is not None:
            if parent in seen or parent not in by_id:
                raise error(422, "TREE_STRUCTURE_INVALID", "树节点循环或断链")
            seen.add(parent)
            parent = by_id[parent]["parent_id"]


def register_personal_tree_routes(app, database, actor, verify_csrf, ApiError):
    def write_actor(request: Request, key: str = Header(alias="Idempotency-Key"),
                    subject=Depends(actor)):
        if subject["_auth_method"] != "cookie":
            raise ApiError(403, "ACCESS_DENIED", "需要会话登录")
        verify_csrf(request, subject)
        if not key or len(key) > 200:
            raise ApiError(422, "VALIDATION_FAILED", "无效的幂等键")
        return subject, key

    def owned(conn, tree_id, subject, lock=False):
        sql = "SELECT * FROM personal_trees WHERE id=? AND owner_id=?"
        if lock and database.postgres:
            sql += " FOR UPDATE"
        row = conn.execute(sql, (tree_id, subject["id"])).fetchone()
        if not row:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        return row

    def prior(conn, subject, action, key, request_digest):
        row = conn.execute("SELECT request_hash,response_json FROM idempotency "
                           "WHERE actor_id=? AND action=? AND key=?",
                           (subject["id"], action, key)).fetchone()
        if row and row["request_hash"] != request_digest:
            raise ApiError(409, "IDEMPOTENCY_KEY_REUSED", "幂等键已用于其他请求")
        return json.loads(row["response_json"]) if row else None

    def remember(conn, subject, action, key, request_digest, response):
        conn.execute("INSERT INTO idempotency(actor_id,action,key,request_hash,response_json) "
                     "VALUES (?,?,?,?,?)", (subject["id"], action, key, request_digest,
                                             canonical(response)))

    def project_nodes(conn, document, subject):
        nodes = []
        for node in document["nodes"]:
            projected = dict(node)
            projected["concept"] = None
            projected["reference_unavailable"] = False
            if node["concept_id"]:
                concept = conn.execute("SELECT * FROM concepts WHERE id=?", (node["concept_id"],)).fetchone()
                if concept and can_read(conn, subject, concept):
                    published = conn.execute("SELECT id,title FROM revisions WHERE id=?",
                                             (concept["published_revision_id"],)).fetchone()
                    if published:
                        projected["concept"] = {"concept_id": concept["id"],
                                                "revision_id": published["id"], "title": published["title"]}
                    else:
                        projected["concept_id"] = None
                        projected["reference_unavailable"] = True
                else:
                    projected["concept_id"] = None
                    projected["reference_unavailable"] = True
            nodes.append(projected)
        return nodes

    def recheck_replay(conn, response, subject):
        raw = [{key: value for key, value in node.items()
                if key not in ("concept", "reference_unavailable")} for node in response["nodes"]]
        return {**response, "nodes": project_nodes(conn, {"nodes": raw}, subject)}

    def view(conn, tree, subject):
        revision = conn.execute("SELECT document_json FROM personal_tree_revisions "
                                "WHERE tree_id=? AND version=?",
                                (tree["id"], tree["current_version"])).fetchone()
        document = json.loads(revision["document_json"])
        return {"schema_version": 1, "tree_id": tree["id"], "root_node_id": tree["root_node_id"],
                "version": tree["current_version"], "title": tree["title"],
                "nodes": project_nodes(conn, document, subject)}

    @app.get("/api/v1/personal-trees", response_model=list[TreeSummary])
    def list_owned(subject=Depends(actor)):
        with database.connection() as conn:
            rows = conn.execute(
                "SELECT id AS tree_id, title, current_version AS revision FROM personal_trees "
                "WHERE owner_id=? ORDER BY updated_at DESC, id", (subject["id"],)
            ).fetchall()
            return [dict(row) for row in rows]

    @app.post("/api/v1/personal-trees", response_model=TreeView, status_code=201)
    def create(payload: TreeCreate, credentials=Depends(write_actor)):
        subject, key = credentials
        request_digest = digest(payload.model_dump())
        with database.transaction() as conn:
            if database.postgres:
                conn.execute("SELECT pg_advisory_xact_lock(20261204, hashtext(?))",
                             (subject["id"] + ":personal_tree_create:" + key,))
            old = prior(conn, subject, "personal_tree_create", key, request_digest)
            if old is not None:
                return recheck_replay(conn, old, subject)
            tree_id, root_id, at = new_id(), new_id(), now()
            document = {"nodes": [TreeNode(id=root_id, title=payload.title, sort_key=0).model_dump()]}
            conn.execute("INSERT INTO personal_trees VALUES (?,?,?,?,?,?,?)",
                         (tree_id, subject["id"], payload.title, root_id, 1, at, at))
            conn.execute("INSERT INTO personal_tree_revisions VALUES (?,?,?,?,?,?)",
                         (tree_id, 1, canonical(document), digest(document), subject["id"], at))
            conn.execute("INSERT INTO personal_tree_revision_metadata VALUES (?,?,?,?,?,?)",
                         (tree_id, 1, payload.title, "create", None, None))
            tree = owned(conn, tree_id, subject)
            response = view(conn, tree, subject)
            remember(conn, subject, "personal_tree_create", key, request_digest, response)
            return response

    @app.get("/api/v1/personal-trees/{tree_id}", response_model=TreeView)
    def get(tree_id: str, subject=Depends(actor)):
        with database.connection() as conn:
            return view(conn, owned(conn, tree_id, subject), subject)

    @app.put("/api/v1/personal-trees/{tree_id}", response_model=TreeView)
    def save(tree_id: str, payload: TreeSave, credentials=Depends(write_actor)):
        subject, key = credentials
        request_digest = digest(payload.model_dump())
        action = "personal_tree_save:" + tree_id
        with database.transaction() as conn:
            tree = owned(conn, tree_id, subject, lock=True)
            old = prior(conn, subject, action, key, request_digest)
            if old is not None:
                return recheck_replay(conn, old, subject)
            if tree["current_version"] != payload.expected_version:
                raise ApiError(409, "TREE_VERSION_CONFLICT", "个人树版本已更新",
                               str(tree["current_version"]))
            nodes = [node.model_dump() for node in payload.nodes]
            validate_nodes(nodes, tree["root_node_id"], ApiError)
            previous_revision = conn.execute("SELECT document_json FROM personal_tree_revisions "
                                             "WHERE tree_id=? AND version=?",
                                             (tree_id, tree["current_version"])).fetchone()
            previous_nodes = {node["id"]: node for node in json.loads(previous_revision["document_json"])["nodes"]}
            preserved_hidden = set()
            for node in nodes:
                if not node["reference_unavailable"]:
                    continue
                prior_node = previous_nodes.get(node["id"])
                prior_id = prior_node.get("concept_id") if prior_node else None
                if node["concept_id"] is not None or not prior_id:
                    raise ApiError(422, "TREE_STRUCTURE_INVALID", "关联占位无效")
                prior_concept = conn.execute("SELECT * FROM concepts WHERE id=?", (prior_id,)).fetchone()
                if prior_concept and can_read(conn, subject, prior_concept):
                    raise ApiError(409, "TREE_VERSION_CONFLICT", "关联权限已变化", str(tree["current_version"]))
                node["concept_id"] = prior_id
                node["reference_unavailable"] = False
                preserved_hidden.add(node["id"])
            for node in nodes:
                if node["concept_id"] and node["id"] not in preserved_hidden:
                    concept = conn.execute("SELECT * FROM concepts WHERE id=?", (node["concept_id"],)).fetchone()
                    if not concept or not can_read(conn, subject, concept):
                        raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
            at, version = now(), tree["current_version"] + 1
            document = {"nodes": nodes}
            conn.execute("INSERT INTO personal_tree_revisions VALUES (?,?,?,?,?,?)",
                         (tree_id, version, canonical(document), digest(document), subject["id"], at))
            conn.execute("INSERT INTO personal_tree_revision_metadata VALUES (?,?,?,?,?,?)",
                         (tree_id, version, payload.title, "save", None, None))
            conn.execute("UPDATE personal_trees SET title=?,current_version=?,updated_at=? WHERE id=?",
                         (payload.title, version, at, tree_id))
            response = view(conn, owned(conn, tree_id, subject), subject)
            remember(conn, subject, action, key, request_digest, response)
            return response

    def revision_record(conn, tree, version):
        row = conn.execute("SELECT * FROM personal_tree_revisions WHERE tree_id=? AND version=?",
                           (tree["id"], version)).fetchone()
        if not row:
            raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        document = json.loads(row["document_json"])
        if digest(document) != row["content_sha256"]:
            raise ApiError(409, "TREE_REVISION_CONFLICT", "个人树历史修订校验失败")
        return row, document

    def revision_summary(conn, tree, row, document):
        metadata = conn.execute("SELECT * FROM personal_tree_revision_metadata WHERE tree_id=? AND version=?",
                                (tree["id"], row["version"])).fetchone()
        root = next((node for node in document["nodes"] if node["id"] == tree["root_node_id"]), None)
        if not root:
            raise ApiError(409, "TREE_REVISION_CONFLICT", "个人树历史结构无效")
        if metadata:
            title, exact = metadata["title"], True
        elif row["version"] == tree["current_version"]:
            title, exact = tree["title"], True
        else:
            title, exact = root["title"], False
        return {"version": row["version"], "title": title, "title_is_exact": exact,
                "content_sha256": row["content_sha256"], "created_at": row["created_at"],
                "origin_kind": metadata["origin_kind"] if metadata else "legacy",
                "restored_from_version": metadata["restored_from_version"] if metadata else None,
                "reason": metadata["reason"] if metadata else None}

    def revision_view(conn, tree, version, subject):
        row, document = revision_record(conn, tree, version)
        summary = revision_summary(conn, tree, row, document)
        return {"schema_version": 1, "tree_id": tree["id"], "root_node_id": tree["root_node_id"],
                "version": version, "current_version": tree["current_version"],
                "title": summary["title"], "title_is_exact": summary["title_is_exact"],
                "content_sha256": summary["content_sha256"], "created_at": summary["created_at"],
                "origin_kind": summary["origin_kind"],
                "restored_from_version": summary["restored_from_version"], "reason": summary["reason"],
                "nodes": project_nodes(conn, document, subject)}

    @app.get("/api/v1/personal-trees/{tree_id}/revisions", response_model=RevisionList)
    def history(tree_id: str, limit: int = Query(default=50, ge=1, le=100),
                cursor: Optional[int] = Query(default=None, ge=1), subject=Depends(actor)):
        with database.connection() as conn:
            tree = owned(conn, tree_id, subject)
            if cursor is not None:
                revision_record(conn, tree, cursor)
            sql = "SELECT * FROM personal_tree_revisions WHERE tree_id=?"
            params = [tree_id]
            if cursor is not None:
                sql += " AND version<?"
                params.append(cursor)
            sql += " ORDER BY version DESC LIMIT ?"
            params.append(limit + 1)
            rows = conn.execute(sql, tuple(params)).fetchall()
            items = []
            for row in rows[:limit]:
                checked, document = revision_record(conn, tree, row["version"])
                items.append(revision_summary(conn, tree, checked, document))
            return {"items": items, "next_cursor": items[-1]["version"] if len(rows) > limit else None}

    @app.get("/api/v1/personal-trees/{tree_id}/revisions/{version}", response_model=TreeRevisionView)
    def get_revision(tree_id: str, version: int, subject=Depends(actor)):
        with database.connection() as conn:
            return revision_view(conn, owned(conn, tree_id, subject), version, subject)

    @app.get("/api/v1/personal-trees/{tree_id}/diff", response_model=TreeDiffView)
    def compare(tree_id: str, from_version: int = Query(ge=1), to_version: int = Query(ge=1),
                subject=Depends(actor)):
        with database.connection() as conn:
            tree = owned(conn, tree_id, subject)
            before = revision_view(conn, tree, from_version, subject)
            after = revision_view(conn, tree, to_version, subject)
            old_nodes = {node["id"]: node for node in before["nodes"]}
            new_nodes = {node["id"]: node for node in after["nodes"]}
            changes = []
            for node_id in sorted(old_nodes.keys() | new_nodes.keys()):
                old, new = old_nodes.get(node_id), new_nodes.get(node_id)
                if old is None:
                    kinds = ["added"]
                elif new is None:
                    kinds = ["removed"]
                else:
                    kinds = []
                    if (old["parent_id"], old["sort_key"]) != (new["parent_id"], new["sort_key"]):
                        kinds.append("structure")
                    if any(old[key] != new[key] for key in
                           ("title", "note", "concept_id", "reference_unavailable", "concept")):
                        kinds.append("content")
                    if (old["canvas_x"], old["canvas_y"]) != (new["canvas_x"], new["canvas_y"]):
                        kinds.append("position")
                if kinds:
                    changes.append({"node_id": node_id, "kinds": kinds, "before": old, "after": new})
            return {"tree_id": tree_id, "from_version": from_version, "to_version": to_version,
                    "current_version": tree["current_version"], "changes": changes}

    @app.post("/api/v1/personal-trees/{tree_id}/restore", response_model=TreeRevisionView,
              status_code=201)
    def restore(tree_id: str, payload: TreeRestore, credentials=Depends(write_actor)):
        subject, key = credentials
        action = "personal_tree_restore:" + tree_id
        request_digest = digest(payload.model_dump())
        with database.transaction() as conn:
            tree = owned(conn, tree_id, subject, lock=True)
            old = prior(conn, subject, action, key, request_digest)
            if old is not None:
                return revision_view(conn, tree, old["version"], subject)
            if tree["current_version"] != payload.expected_version:
                raise ApiError(409, "TREE_VERSION_CONFLICT", "个人树版本已更新",
                               str(tree["current_version"]))
            if payload.source_version >= tree["current_version"]:
                raise ApiError(422, "VALIDATION_FAILED", "恢复来源必须早于当前修订")
            source_row, document = revision_record(conn, tree, payload.source_version)
            validate_nodes(document["nodes"], tree["root_node_id"], ApiError)
            for node in document["nodes"]:
                TreeNode.model_validate(node)
            source_summary = revision_summary(conn, tree, source_row, document)
            at, version = now(), tree["current_version"] + 1
            conn.execute("INSERT INTO personal_tree_revisions VALUES (?,?,?,?,?,?)",
                         (tree_id, version, canonical(document), digest(document), subject["id"], at))
            conn.execute("INSERT INTO personal_tree_revision_metadata VALUES (?,?,?,?,?,?)",
                         (tree_id, version, source_summary["title"], "restore",
                          payload.source_version, payload.reason))
            updated = conn.execute("UPDATE personal_trees SET title=?,current_version=?,updated_at=? "
                                   "WHERE id=? AND current_version=?",
                                   (source_summary["title"], version, at, tree_id, payload.expected_version))
            if updated.rowcount != 1:
                raise ApiError(409, "TREE_VERSION_CONFLICT", "个人树版本已更新")
            conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                         (subject["id"], "personal_tree_restore", tree_id, "ok", at))
            response = revision_view(conn, owned(conn, tree_id, subject), version, subject)
            remember(conn, subject, action, key, request_digest, response)
            return response
