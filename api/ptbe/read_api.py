"""Synthetic W1 world tree read paths. All projections recheck source rows."""
import base64
import json
from fastapi import Depends, Query

from .api_models import (CategoryDetail, CategoryView, ConceptView, Page,
                         PlacementView, RelationView, SearchResult, TaxonomyView)
from .contracts import CONCEPT_TYPES, RELATION_TYPES
from .domain import can_read, can_read_level


LABELS = {item["code"]: item for item in RELATION_TYPES}


def encode_cursor(key):
    return base64.urlsafe_b64encode(json.dumps(key, ensure_ascii=False).encode()).decode().rstrip("=")


def decode_cursor(cursor, error):
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        value = json.loads(raw)
        if (not isinstance(value, list) or len(value) != 2 or
                not isinstance(value[0], (int, str)) or not isinstance(value[1], str)):
            raise ValueError("invalid cursor")
        return tuple(value)
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError, base64.binascii.Error):
        raise error(422, "VALIDATION_FAILED", "分页游标无效")


def page(items, limit, cursor, key, error):
    marker = decode_cursor(cursor, error)
    ordered = sorted(items, key=key)
    if marker is not None:
        try:
            ordered = [item for item in ordered if key(item) > marker]
        except TypeError:
            raise error(422, "VALIDATION_FAILED", "分页游标无效")
    selected = ordered[:limit]
    return {"items": selected, "next_cursor": encode_cursor(key(selected[-1]))
            if len(ordered) > limit else None}


def register_read_routes(app, database, actor, error):
    def category_visible(conn, subject, category):
        seen = set()
        while category:
            if category["id"] in seen or category["status"] != "published":
                return False
            seen.add(category["id"])
            if not can_read_level(conn, subject, category["required_level"], category["domain_code"]):
                return False
            category = conn.execute("SELECT * FROM categories WHERE id=?",
                                    (category["parent_id"],)).fetchone() if category["parent_id"] else None
        return True

    def visible_placements(conn, subject, concept_id):
        rows = conn.execute("SELECT c.* FROM categories c JOIN concept_placements p ON p.category_id=c.id "
                            "WHERE p.concept_id=? ORDER BY c.taxonomy_kind,c.sort_key,c.id", (concept_id,)).fetchall()
        return [{"category_id": row["id"], "category_title": row["title"],
                 "kind": row["taxonomy_kind"]} for row in rows if category_visible(conn, subject, row)]

    def concept_projection(conn, subject, concept):
        revision = conn.execute("SELECT * FROM revisions WHERE id=?",
                                (concept["published_revision_id"],)).fetchone()
        sources = [dict(row) for row in conn.execute(
            "SELECT s.label FROM sources s JOIN concept_sources cs ON cs.source_id=s.id "
            "WHERE cs.concept_id=? AND s.status='published' ORDER BY s.id", (concept["id"],))]
        return {"concept_id": concept["id"], "revision_id": revision["id"],
                "title": revision["title"], "type_code": concept["type_code"],
                "visible_summary": revision["summary"] or revision["title"],
                "body_segments": [{"text": revision["body"]}],
                "placements": visible_placements(conn, subject, concept["id"]),
                "sources": sources, "policy_label": "通识" if concept["required_level"] == 1 else "领域进阶",
                "capabilities": ["read", "reference", "propose"]}

    def load_visible_category(conn, subject, category_id):
        row = conn.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone()
        if not row or not category_visible(conn, subject, row):
            raise error(404, "RESOURCE_NOT_FOUND", "资源不存在")
        return row

    def category_projection(conn, subject, category):
        children = conn.execute("SELECT * FROM categories WHERE parent_id=?", (category["id"],)).fetchall()
        return {"category_id": category["id"], "code": category["code"],
                "title": category["title"], "parent_id": category["parent_id"],
                "sort_key": category["sort_key"],
                "visible_child_count": sum(category_visible(conn, subject, child) for child in children),
                "capabilities": ["read"]}

    @app.get("/api/v1/taxonomies", response_model=Page[TaxonomyView])
    def taxonomies(subject=Depends(actor)):
        with database.connection() as conn:
            rows = conn.execute("SELECT * FROM taxonomies ORDER BY kind").fetchall()
            result = []
            for row in rows:
                root = conn.execute("SELECT * FROM categories WHERE id=?", (row["root_category_id"],)).fetchone()
                if root and category_visible(conn, subject, root):
                    result.append({"kind": row["kind"], "title": row["title"],
                                   "root_category_id": row["root_category_id"]})
            return {"items": result, "next_cursor": None}

    @app.get("/api/v1/categories/{category_id}", response_model=CategoryDetail)
    def category_detail(category_id: str, subject=Depends(actor)):
        with database.connection() as conn:
            row = load_visible_category(conn, subject, category_id)
            result = category_projection(conn, subject, row)
            ancestors = []
            parent_id = row["parent_id"]
            while parent_id:
                parent = conn.execute("SELECT id,title,parent_id FROM categories WHERE id=?", (parent_id,)).fetchone()
                if not parent:
                    break
                ancestors.append({"id": parent["id"], "title": parent["title"]})
                parent_id = parent["parent_id"]
            result["ancestors"] = list(reversed(ancestors))
            return result

    @app.get("/api/v1/categories/{category_id}/children", response_model=Page[CategoryView])
    def category_children(category_id: str, limit: int = Query(default=50, ge=1, le=100),
                          cursor: str = None, subject=Depends(actor)):
        with database.connection() as conn:
            load_visible_category(conn, subject, category_id)
            rows = conn.execute("SELECT * FROM categories WHERE parent_id=?", (category_id,)).fetchall()
            visible = [category_projection(conn, subject, row) for row in rows
                       if category_visible(conn, subject, row)]
            return page(visible, limit, cursor, lambda item: (item["sort_key"], item["category_id"]), error)

    @app.get("/api/v1/categories/{category_id}/concepts", response_model=Page[ConceptView])
    def category_concepts(category_id: str, limit: int = Query(default=50, ge=1, le=100),
                          cursor: str = None, subject=Depends(actor)):
        with database.connection() as conn:
            load_visible_category(conn, subject, category_id)
            rows = conn.execute("SELECT c.* FROM concepts c JOIN concept_placements p ON p.concept_id=c.id "
                                "WHERE p.category_id=?", (category_id,)).fetchall()
            visible = [concept_projection(conn, subject, row) for row in rows if can_read(conn, subject, row)]
            return page(visible, limit, cursor, lambda item: (item["title"], item["concept_id"]), error)

    @app.get("/api/v1/concepts/{concept_id}", response_model=ConceptView)
    def concept_detail(concept_id: str, subject=Depends(actor)):
        with database.connection() as conn:
            concept = conn.execute("SELECT * FROM concepts WHERE id=?", (concept_id,)).fetchone()
            if not concept or not can_read(conn, subject, concept):
                raise error(404, "RESOURCE_NOT_FOUND", "资源不存在")
            return concept_projection(conn, subject, concept)

    @app.get("/api/v1/concepts/{concept_id}/placements", response_model=Page[PlacementView])
    def concept_placements(concept_id: str, subject=Depends(actor)):
        with database.connection() as conn:
            concept = conn.execute("SELECT * FROM concepts WHERE id=?", (concept_id,)).fetchone()
            if not concept or not can_read(conn, subject, concept):
                raise error(404, "RESOURCE_NOT_FOUND", "资源不存在")
            return {"items": visible_placements(conn, subject, concept_id), "next_cursor": None}

    @app.get("/api/v1/concepts/{concept_id}/relations", response_model=Page[RelationView])
    def concept_relations(concept_id: str, direction: str = "both", limit: int = Query(default=50, ge=1, le=100),
                          cursor: str = None, subject=Depends(actor)):
        if direction not in ("out", "in", "both"):
            raise error(422, "VALIDATION_FAILED", "关系方向无效")
        with database.connection() as conn:
            concept = conn.execute("SELECT * FROM concepts WHERE id=?", (concept_id,)).fetchone()
            if not concept or not can_read(conn, subject, concept):
                raise error(404, "RESOURCE_NOT_FOUND", "资源不存在")
            rows = conn.execute("SELECT r.*,s.label AS evidence FROM relations r JOIN sources s ON s.id=r.source_id "
                                "WHERE r.status='published' AND s.status='published' "
                                "AND (r.from_concept_id=? OR r.to_concept_id=?)",
                                (concept_id, concept_id)).fetchall()
            result = []
            for row in rows:
                outgoing = row["from_concept_id"] == concept_id
                if direction != "both" and direction != ("out" if outgoing else "in"):
                    continue
                target_id = row["to_concept_id"] if outgoing else row["from_concept_id"]
                target = conn.execute("SELECT * FROM concepts WHERE id=?", (target_id,)).fetchone()
                if not target or not can_read(conn, subject, target):
                    continue
                revision = conn.execute("SELECT title FROM revisions WHERE id=?",
                                        (target["published_revision_id"],)).fetchone()
                labels = LABELS.get(row["type_code"])
                if not labels:
                    continue
                result.append({"relation_id": row["id"], "from_concept_id": row["from_concept_id"],
                               "to_concept_id": row["to_concept_id"], "type_code": row["type_code"],
                               "direction": "out" if outgoing else "in",
                               "label": labels["forward_label" if outgoing else "inverse_label"],
                               "target": {"concept_id": target_id, "title": revision["title"]},
                               "scope": row["scope"], "evidence": row["evidence"]})
            return page(result, limit, cursor, lambda item: (item["relation_id"], item["direction"]), error)

    @app.get("/api/v1/search", response_model=Page[SearchResult])
    def search(q: str = Query(min_length=1, max_length=100), kind: str = None, branch_id: str = None,
               type: str = None, relation_type: str = None,
               limit: int = Query(default=50, ge=1, le=100), cursor: str = None, subject=Depends(actor)):
        if kind not in (None, "life", "discipline"):
            raise error(422, "VALIDATION_FAILED", "目录视角无效")
        if type is not None and type not in CONCEPT_TYPES:
            raise error(422, "VALIDATION_FAILED", "知识类型无效")
        if relation_type is not None and relation_type not in LABELS:
            raise error(422, "VALIDATION_FAILED", "关系类型无效")
        with database.connection() as conn:
            if branch_id:
                load_visible_category(conn, subject, branch_id)
            rows = conn.execute("SELECT * FROM concepts WHERE status='published'").fetchall()
            result = []
            for row in rows:
                if not can_read(conn, subject, row):
                    continue
                if type is not None and row["type_code"] != type:
                    continue
                if relation_type is not None and not has_visible_relation(conn, subject, row["id"], relation_type):
                    continue
                projection = concept_projection(conn, subject, row)
                if q.casefold() not in (projection["title"] + " " +
                                        " ".join(segment["text"] for segment in projection["body_segments"])).casefold():
                    continue
                placements = [item for item in projection["placements"]
                              if kind is None or item["kind"] == kind]
                if kind is not None and not placements:
                    continue
                if branch_id:
                    placements = [item for item in placements if is_descendant(conn, item["category_id"], branch_id)]
                    if not placements:
                        continue
                result.append({**projection, "matched_paths": [item["category_title"] for item in placements]})
            return page(result, limit, cursor, lambda item: (item["title"], item["concept_id"]), error)


def is_descendant(conn, category_id, ancestor_id):
    seen = set()
    while category_id and category_id not in seen:
        if category_id == ancestor_id:
            return True
        seen.add(category_id)
        row = conn.execute("SELECT parent_id FROM categories WHERE id=?", (category_id,)).fetchone()
        category_id = row["parent_id"] if row else None
    return False


def has_visible_relation(conn, subject, concept_id, relation_type):
    rows = conn.execute("SELECT r.*,s.status AS source_status FROM relations r "
                        "JOIN sources s ON s.id=r.source_id "
                        "WHERE r.type_code=? AND (r.from_concept_id=? OR r.to_concept_id=?)",
                        (relation_type, concept_id, concept_id)).fetchall()
    for row in rows:
        if row["status"] != "published" or row["source_status"] != "published":
            continue
        other_id = row["to_concept_id"] if row["from_concept_id"] == concept_id else row["from_concept_id"]
        other = conn.execute("SELECT * FROM concepts WHERE id=?", (other_id,)).fetchone()
        if other and can_read(conn, subject, other):
            return True
    return False
