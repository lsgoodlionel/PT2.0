"""Serve internal trial coverage from a verified base inventory and its live review ledger."""
import hashlib
import json
from collections import defaultdict

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from .kb_placement_coverage import render_inventory


def approved_placements(conn, base_digest):
    """Read one consistent statement snapshot, keeping one record per concept and directory."""
    rows = conn.execute("""
        SELECT r.package_id,r.payload_json,p.digest_sha256,d.actor_id,d.reason,d.at
        FROM kb_staging_records r
        JOIN kb_staging_packages p ON p.package_id=r.package_id
        JOIN kb_package_review_sessions s ON s.package_id=p.package_id AND s.digest_sha256=p.digest_sha256
        JOIN kb_package_review_decisions d ON d.package_id=s.package_id AND d.digest_sha256=s.digest_sha256
        WHERE r.kind='placement_request' AND s.state='approved_internal' AND d.decision='approve'
        ORDER BY p.created_at DESC,r.package_id,d.at,d.id
    """)
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["package_id"]].append(row)
    approvals = defaultdict(list)
    seen = set()
    for pid, decisions in grouped.items():
        record = json.loads(decisions[0]["payload_json"])
        if record["base_digest"] != base_digest:
            continue
        body = json.dumps(record, ensure_ascii=False, sort_keys=True).encode()
        if hashlib.sha256(body).hexdigest() != decisions[0]["digest_sha256"]:
            continue
        code = record["concept"]["code"]
        key = (code, record["category_code"])
        if key in seen:
            continue
        seen.add(key)
        approvals[code].append({
            **record, "package_id": pid,
            "decisions": [{k: row[k] for k in ("actor_id", "reason", "at")} for row in decisions],
        })
    return approvals


def coverage_app(base, connect, review_url):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/", response_class=HTMLResponse)
    def page(concept: str = ""):
        with connect() as conn:
            reviews = approved_placements(conn, base["digest"])
        html = render_inventory(base["version"], base["digest"], base["concepts"],
                                approvals=reviews, review_url=review_url, focus=concept)
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    return app
