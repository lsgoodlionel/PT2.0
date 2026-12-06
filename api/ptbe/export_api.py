"""Versioned, authorization-filtered world graph exports with live download checks."""
import csv
import hashlib
import io
import json
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import uuid4

from fastapi import Depends, Header, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .domain import can_read, can_read_level, now, valid_until
from .read_api import is_descendant


MAX_NODES = 100
MAX_EDGES = 200
MAX_SOURCES = 200
FIELD_NAMES = {
    "concept": ("title", "summary", "body"),
    "relation": ("type_code", "scope"),
    "source": ("label",),
}


class ExportRequest(BaseModel):
    schema_version: Literal[1]
    root_category_id: str = Field(min_length=1, max_length=200)
    format: Literal["json", "csv"]


class ExportTicket(BaseModel):
    export_id: str
    schema_version: Literal[1]
    format: Literal["json", "csv"]
    root_category_id: str
    expires_at: str
    download_path: str
    node_count: int
    edge_count: int
    source_count: int


class ExportNode(BaseModel):
    id: str
    revision_id: str
    fields: dict[str, str]
    source_ids: list[str]


class ExportEdge(BaseModel):
    id: str
    from_id: str
    to_id: str
    fields: dict[str, str]
    source_id: str


class ExportSource(BaseModel):
    id: str
    fields: dict[str, str]


class ExportPayload(BaseModel):
    schema_version: Literal[1]
    root_category_id: str
    nodes: list[ExportNode]
    edges: list[ExportEdge]
    sources: list[ExportSource]


def _canonical(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _digest(payload):
    return hashlib.sha256(_canonical(payload)).hexdigest()


def _category_visible(conn, actor, category):
    seen = set()
    while category:
        if category["id"] in seen or category["status"] != "published":
            return False
        seen.add(category["id"])
        if not can_read_level(conn, actor, category["required_level"], category["domain_code"]):
            return False
        category = conn.execute("SELECT * FROM categories WHERE id=?",
                                (category["parent_id"],)).fetchone() if category["parent_id"] else None
    return True


def _grant(conn, actor, kind, resource_id, field=None):
    if field is None:
        row = conn.execute("SELECT * FROM export_object_grants WHERE resource_kind=? AND resource_id=?",
                           (kind, resource_id)).fetchone()
    else:
        row = conn.execute("SELECT * FROM export_field_grants WHERE resource_kind=? AND resource_id=? AND field_name=?",
                           (kind, resource_id, field)).fetchone()
    return bool(row and row["allow_export"] and valid_until(row["expires_at"]) and
                can_read_level(conn, actor, row["required_level"], row["domain_code"]))


def _fields(conn, actor, kind, resource_id, values):
    return {field: values[field] for field in FIELD_NAMES[kind]
            if field in values and _grant(conn, actor, kind, resource_id, field)}


def _project(conn, actor, root_id, ApiError):
    root = conn.execute("SELECT * FROM categories WHERE id=?", (root_id,)).fetchone()
    if not root or not _category_visible(conn, actor, root):
        raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
    placements = conn.execute("SELECT p.concept_id,p.category_id FROM concept_placements p"
                              " JOIN categories c ON c.id=p.category_id WHERE c.status='published'").fetchall()
    included = {}
    for placement in placements:
        category = conn.execute("SELECT * FROM categories WHERE id=?", (placement["category_id"],)).fetchone()
        if not category or not is_descendant(conn, category["id"], root_id) or not _category_visible(conn, actor, category):
            continue
        concept = conn.execute("SELECT * FROM concepts WHERE id=?", (placement["concept_id"],)).fetchone()
        if (not concept or not can_read(conn, actor, concept) or
                not _grant(conn, actor, "concept", concept["id"])):
            continue
        included.setdefault(concept["id"], concept)
    if len(included) > MAX_NODES:
        raise ApiError(413, "EXPORT_TOO_LARGE", "导出范围过大")
    if not included:
        raise ApiError(403, "EXPORT_NOT_ALLOWED", "当前范围没有可导出内容")
    nodes = []
    sources = {}

    def include_source(source_id):
        if source_id in sources:
            return True
        row = conn.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
        if not row or row["status"] != "published" or not _grant(conn, actor, "source", source_id):
            return False
        fields = _fields(conn, actor, "source", source_id, {"label": row["label"]})
        if not fields:
            return False
        sources[source_id] = {"id": source_id, "fields": fields}
        return True

    for concept_id, concept in sorted(included.items()):
        revision = conn.execute("SELECT * FROM revisions WHERE id=?",
                                (concept["published_revision_id"],)).fetchone()
        if not revision:
            raise ApiError(409, "EXPORT_REVISION_CONFLICT", "发布修订不可用")
        fields = _fields(conn, actor, "concept", concept_id,
                         {"title": revision["title"], "summary": revision["summary"],
                          "body": revision["body"]})
        source_ids = []
        for row in conn.execute("SELECT source_id FROM concept_sources WHERE concept_id=? ORDER BY source_id",
                                (concept_id,)):
            if include_source(row["source_id"]):
                source_ids.append(row["source_id"])
        nodes.append({"id": concept_id, "revision_id": revision["id"],
                      "fields": fields, "source_ids": source_ids})

    edges = []
    for relation in conn.execute("SELECT * FROM relations WHERE status='published' ORDER BY id"):
        if (relation["from_concept_id"] not in included or relation["to_concept_id"] not in included or
                not _grant(conn, actor, "relation", relation["id"]) or
                not include_source(relation["source_id"])):
            continue
        fields = _fields(conn, actor, "relation", relation["id"],
                         {"type_code": relation["type_code"], "scope": relation["scope"]})
        edges.append({"id": relation["id"], "from_id": relation["from_concept_id"],
                      "to_id": relation["to_concept_id"], "fields": fields,
                      "source_id": relation["source_id"]})
    if len(edges) > MAX_EDGES or len(sources) > MAX_SOURCES:
        raise ApiError(413, "EXPORT_TOO_LARGE", "导出范围过大")
    return {"schema_version": 1, "root_category_id": root_id,
            "nodes": nodes, "edges": edges,
            "sources": [sources[source_id] for source_id in sorted(sources)]}


def _csv_cell(value):
    text = str(value)
    if text.lstrip(" \t\r\n\ufeff\u200b\u200c\u200d").startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _csv_bytes(payload):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\r\n")
    writer.writerow(("schema_version", "kind", "id", "from_id", "to_id", "source_id", "field", "value", "revision_id"))
    for node in payload["nodes"]:
        if not node["fields"]:
            writer.writerow([_csv_cell(x) for x in (1, "node", node["id"], "", "", "", "", "",
                                                    node["revision_id"])])
        for field, value in sorted(node["fields"].items()):
            writer.writerow([_csv_cell(x) for x in (1, "node", node["id"], "", "", "", field, value,
                                                    node["revision_id"])])
        for source_id in node["source_ids"]:
            writer.writerow([_csv_cell(x) for x in (1, "node_source", node["id"], "", "",
                                                    source_id, "", "", node["revision_id"])])
    for edge in payload["edges"]:
        if not edge["fields"]:
            writer.writerow([_csv_cell(x) for x in (1, "edge", edge["id"], edge["from_id"],
                                                    edge["to_id"], edge["source_id"], "", "", "")])
        for field, value in sorted(edge["fields"].items()):
            writer.writerow([_csv_cell(x) for x in (1, "edge", edge["id"], edge["from_id"],
                                                    edge["to_id"], edge["source_id"], field, value, "")])
    for source in payload["sources"]:
        for field, value in sorted(source["fields"].items()):
            writer.writerow([_csv_cell(x) for x in (1, "source", source["id"], "", "", "", field, value, "")])
    return stream.getvalue().encode("utf-8-sig")


def register_export_routes(app, database, actor, verify_csrf, ApiError):
    def ticket(row, payload):
        return {"export_id": row["id"], "schema_version": 1, "format": row["format"],
                "root_category_id": row["root_category_id"], "expires_at": row["expires_at"],
                "download_path": f"/api/v1/exports/{row['id']}/download",
                "node_count": len(payload["nodes"]), "edge_count": len(payload["edges"]),
                "source_count": len(payload["sources"])}

    @app.post("/api/v1/exports", status_code=201, response_model=ExportTicket)
    def create_export(payload: ExportRequest, request: Request,
                      key: str = Header(alias="Idempotency-Key"), subject=Depends(actor)):
        if subject["_auth_method"] != "cookie":
            raise ApiError(403, "ACCESS_DENIED", "需要会话登录")
        verify_csrf(request, subject)
        if not key or len(key) > 200:
            raise ApiError(422, "VALIDATION_FAILED", "无效的幂等键")
        request_digest = _digest(payload.model_dump())
        with database.transaction() as conn:
            current = ExportPayload.model_validate(
                _project(conn, subject, payload.root_category_id, ApiError)).model_dump()
            content_digest = _digest(current)
            previous = conn.execute("SELECT * FROM export_jobs WHERE actor_id=? AND idempotency_key=?",
                                    (subject["id"], key)).fetchone()
            if previous:
                if (previous["request_hash"] != request_digest or
                        previous["content_digest"] != content_digest or
                        not valid_until(previous["expires_at"])):
                    raise ApiError(409, "EXPORT_CONFLICT", "导出请求已变化")
                return ticket(previous, current)
            created = datetime.now(timezone.utc)
            expires = (created + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
            export_id = str(uuid4())
            conn.execute("INSERT INTO export_jobs VALUES (?,?,?,?,?,?,?,?,?)",
                         (export_id, subject["id"], payload.root_category_id, payload.format,
                          key, request_digest, content_digest, now(), expires))
            return ticket({"id": export_id, "format": payload.format,
                           "root_category_id": payload.root_category_id, "expires_at": expires}, current)

    @app.get("/api/v1/exports/{export_id}/download", responses={200: {
        "description": "Authorized JSON or CSV attachment",
        "content": {"application/json": {"schema": ExportPayload.model_json_schema()},
                    "text/csv": {"schema": {"type": "string", "format": "binary"}}}}})
    def download_export(export_id: str, subject=Depends(actor)):
        if subject["_auth_method"] != "cookie":
            raise ApiError(403, "ACCESS_DENIED", "需要会话登录")
        with database.connection() as conn:
            job = conn.execute("SELECT * FROM export_jobs WHERE id=? AND actor_id=?",
                               (export_id, subject["id"])).fetchone()
            if not job or not valid_until(job["expires_at"]):
                raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
            try:
                current = ExportPayload.model_validate(
                    _project(conn, subject, job["root_category_id"], ApiError)).model_dump()
            except ApiError as exc:
                if exc.status in (403, 404):
                    raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在") from exc
                raise
            if _digest(current) != job["content_digest"]:
                raise ApiError(404, "RESOURCE_NOT_FOUND", "资源不存在")
            filename = f"pt-graph-{export_id}.{job['format']}"
            headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                       "Content-Disposition": f'attachment; filename="{filename}"'}
            if job["format"] == "json":
                return Response(content=_canonical(current), media_type="application/json", headers=headers)
            return Response(content=_csv_bytes(current), media_type="text/csv; charset=utf-8", headers=headers)
