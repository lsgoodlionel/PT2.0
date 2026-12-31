"""Four-block, loopback-only export trial. Rights and tickets belong to a test reader."""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

if os.environ.get("APP_ENV") != "test":
    raise RuntimeError("isolated trial only")
app = FastAPI(openapi_url=None)
ticket_ttl = int(os.environ.get("TRIAL_TICKET_TTL_SECONDS", "300"))
if ticket_ttl <= 0:
    raise ValueError("ticket TTL must be positive")
reader_port = int(os.environ["TRIAL_READER_PORT"])
admin_port = int(os.environ["TRIAL_ADMIN_PORT"])
reader_host = f"localhost:{reader_port}"
admin_host = f"localhost:{admin_port}"
if reader_port == admin_port:
    raise RuntimeError("separate trial entrances required")
groups = {"A": ("c1", "c2", "c3", "c4"), "B": ("docstring",)}
titles = {"A": "设备维护", "B": "文档字符串"}
cookie = f"l11_dual_{reader_port}"

def digest(data):
    return hashlib.sha256(data).hexdigest()

def checked_json(name, expected):
    raw = Path(name).read_bytes()
    if digest(raw) != expected:
        raise RuntimeError("source fixture changed")
    return json.loads(raw)

def load_material(code):
    if code in ("c3", "c4"):
        rights = checked_json("h3-rights.json", "4215b19fa7f0cdf08d0647bf0750577c655a5d7fb616c89acb4fac679ca1cc3b")
        segments = checked_json("source_segments.json", "1316443ac7925f68fa461185863edfee081e9a252ab2d545ebf902c0e8757f68")
        block = "R29-H3-" + code.upper()
        row = next(item for item in rights["blocks"] if item["block_id"] == block)
        fragments = {item["segment_id"]: item for item in segments}
        binding = {"block_sha256": row["sha256"],
                   "nist_fragment_sha256": [fragments[key]["normalized_sha256"] for key in row["source_segment_ids"]]}
        source_hash = rights["evidence_source"]["sha256"]
    else:
        block = "R29-8-" + code.upper()
        rights = checked_json("fixture.json", "61b695be0dccaba69264b4acd0858ae95cc8852bd87425fd98dcf8b2afeb17b9")
        binding = next(x for x in rights["block_bindings"] if x["block_id"] == block)
        source_hash = rights["input_sha256"]["nist_html"]
    draft = json.loads(Path(code + ".json").read_text())
    body = Path(code + ".txt").read_bytes()
    if (draft["block"] != block or digest(body) != binding["block_sha256"]
            or draft["body_hash"] != digest(body)
            or [s["digest"] for s in draft["sources"]] != binding["nist_fragment_sha256"]
            or draft["source_hash"] != source_hash):
        raise RuntimeError("source binding changed")
    return draft, body.decode()

def load_pep():
    raw = Path("pep-0257.rst").read_bytes()
    version = digest(raw)
    if version != "7db41c5aaea3bfde0463307c72b38d735dc604491cadd059d7f9fe94b8142c0e":
        raise RuntimeError("PEP version changed")
    lines = raw.decode().splitlines()
    body = " ".join(lines[45:48])
    revision = "f22614f903cd50d19e5463913fde6d4a17109de0"
    return {"block": "PEP257-L46-L48", "title": "文档字符串的定义", "body_hash": digest(body.encode()),
            "version": revision, "source_hash": version, "source_version": revision,
            "source_url": f"https://github.com/python/peps/blob/{revision}/peps/pep-0257.rst#L46-L48",
            "sources": [{"id": "PEP257-L46-L48", "locator": "PEP 257，第 46–48 行"}]}, body

materials = {code: load_material(code) for code in groups["A"]}
materials["docstring"] = load_pep()


@contextmanager
def transaction():
    conn = sqlite3.connect(os.environ["TRIAL_DB"], timeout=8)
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
    finally:
        conn.close()

with transaction() as db:
    db.execute("CREATE TABLE IF NOT EXISTS grants(reader TEXT, block TEXT, version TEXT, display INTEGER, export INTEGER, PRIMARY KEY(reader,block,version))")
    db.execute("CREATE TABLE IF NOT EXISTS tickets(ticket TEXT PRIMARY KEY, reader TEXT, bundle TEXT, versions TEXT)")

    if "expires_at" not in {row[1] for row in db.execute("PRAGMA table_info(tickets)")}:
        db.execute("ALTER TABLE tickets ADD COLUMN expires_at INTEGER NOT NULL DEFAULT 0")
    db.execute("""CREATE TABLE IF NOT EXISTS export_requests(
        reader TEXT NOT NULL, request_key TEXT NOT NULL, ticket_value TEXT NOT NULL,
        bundle TEXT NOT NULL, versions TEXT NOT NULL, PRIMARY KEY(reader, request_key))""")
    db.execute("CREATE TABLE IF NOT EXISTS source_versions(version TEXT PRIMARY KEY, withdrawn_at TEXT)")
    for draft, _ in materials.values():
        db.execute("INSERT OR IGNORE INTO source_versions(version) VALUES(?)", (draft["source_hash"],))

source_version = materials["c1"][0]["source_hash"]

def active(db, version):
    row = db.execute("SELECT withdrawn_at FROM source_versions WHERE version=?", (version,)).fetchone()
    return row is not None and row[0] is None

@app.middleware("http")
async def local(req, call):
    host = req.headers.get("host")
    if host != f"localhost:{req.scope['server'][1]}":
        return Response(status_code=403)
    if host not in (reader_host, admin_host) or (req.method == "POST" and req.headers.get("origin") != f"http://{host}"):
        return Response(status_code=403)
    if req.url.path == "/withdraw-source" and host != admin_host:
        return Response(status_code=403)
    response = await call(req)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response

@app.get("/")
@app.get("/tree/maintenance")
def page():
    return FileResponse("index.html")

def grant(db, req, code):
    draft, _ = materials[code]
    block, version = draft["block"], draft["body_hash"]
    reader = digest(req.cookies.get(cookie, "").encode())
    row = db.execute("SELECT display,export FROM grants WHERE reader=? AND block=? AND version=?", (reader,block,version)).fetchone()
    if row is None or not row[0] or not active(db, draft["source_hash"]):
        raise HTTPException(404, "这段正文当前不可访问")
    return reader, bool(row[1])

@app.post("/enter")
def enter(req: Request):
    with transaction() as db:
        if req.cookies.get(cookie):
            if not db.execute("SELECT 1 FROM grants WHERE reader=?", (digest(req.cookies[cookie].encode()),)).fetchone():
                raise HTTPException(404)
            return {"ready": True}
        token = secrets.token_urlsafe(32)
        for draft, _ in materials.values():
            db.execute("INSERT INTO grants VALUES(?,?,?,1,1)", (digest(token.encode()),draft["block"],draft["body_hash"]))
    response = JSONResponse({"ready": True})
    response.set_cookie(cookie,token,httponly=True,samesite="strict")
    return response

def article(code):
    draft, body = materials[code]
    return {"段落": draft["block"], "标题": draft["title"], "正文": body,
            "原创版本": draft["version"], "正文摘要": draft["body_hash"],
            "出处": {"网址": draft["source_url"], "版本": draft["source_version"],
                   "来源摘要": draft["source_hash"], "定位": draft["sources"]}}

@app.get("/blocks")
def read(req: Request):
    with transaction() as db:
        return {code: {"article": article(code), "export": grant(db, req, code)[1]}
                for code in materials if active(db, materials[code][0]["source_hash"])}

def check_bundle(db, req, bundle, denied):
    if bundle not in groups:
        raise HTTPException(404)
    versions = []
    for code in groups[bundle]:
        reader, allowed = grant(db, req, code)
        if not allowed:
            raise HTTPException(denied, "本段导出权限已撤回")
        versions.append(materials[code][0]["body_hash"])
    return reader, json.dumps(versions)

@app.post("/export/{bundle}")
def issue(bundle: str, req: Request):
    with transaction() as db:
        reader, versions = check_bundle(db, req, bundle, 403)
        key = req.headers.get("Idempotency-Key", "")
        if bundle in groups:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", key):
                raise HTTPException(400, "需要有效的导出请求键")
            prior = db.execute("SELECT ticket_value,bundle,versions FROM export_requests WHERE reader=? AND request_key=?",
                               (reader, key)).fetchone()
            if prior:
                if (bundle, versions) != prior[1:]:
                    raise HTTPException(409, "此请求键已用于其他导出内容")
                ticket_row = db.execute("SELECT expires_at FROM tickets WHERE ticket=? AND reader=?",
                                        (digest(prior[0].encode()), reader)).fetchone()
                if not ticket_row or time.time() >= ticket_row[0]:
                    raise HTTPException(410, "票据已到期，请重新申请")
                return {"url": "/download/" + prior[0], "issued": False, "expires_at": ticket_row[0]}
        ticket = secrets.token_urlsafe(32)
        expires_at = int(time.time()) + ticket_ttl
        db.execute("INSERT INTO tickets(ticket,reader,bundle,versions,expires_at) VALUES(?,?,?,?,?)", (digest(ticket.encode()), reader, bundle, versions, expires_at))
        if key:
            db.execute("INSERT INTO export_requests VALUES(?,?,?,?,?)", (reader, key, ticket, bundle, versions))
    return {"url": "/download/" + ticket, "issued": True, "expires_at": expires_at}

@app.get("/download/{ticket}")
def download(ticket: str, req: Request):
    with transaction() as db:
        row = db.execute("SELECT bundle,versions,expires_at FROM tickets WHERE ticket=? AND reader=?",
                         (digest(ticket.encode()), digest(req.cookies.get(cookie,"").encode()))).fetchone()
        if not row:
            raise HTTPException(404)
        _, versions = check_bundle(db, req, row[0], 404)
        if time.time() >= row[2]:
            return Response("下载链接已到期，请返回申请页重新申请。", status_code=410, media_type="text/plain")
        if versions != row[1]:
            raise HTTPException(404)
        payload = {"主题": titles[row[0]], "用途": "隔离试用", "段落": [article(code) for code in groups[row[0]]]}
    return Response(json.dumps(payload, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="maintenance-{row[0]}.json"'})

@app.get("/scope")
def scope(req: Request):
    with transaction() as db:
        return {"active": active(db, source_version),
                "admin": req.headers.get("host") == admin_host,
                "management": f"http://{admin_host}/", "catalog": f"http://{reader_host}/"}

@app.post("/withdraw-source")
def withdraw():
    with transaction() as db:
        db.execute("UPDATE source_versions SET withdrawn_at=CURRENT_TIMESTAMP WHERE version=? AND withdrawn_at IS NULL",
                   (source_version,))
    return {"active": False}
