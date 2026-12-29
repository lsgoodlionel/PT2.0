"""Two-block, loopback-only export trial. Rights and tickets belong to a test reader."""
import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

if os.environ.get("APP_ENV") != "test":
    raise RuntimeError("isolated trial only")
app = FastAPI(openapi_url=None)
origin = "http://localhost:43032"
groups = {"first": ("c1",), "second": ("c2",), "pair": ("c1", "c2")}
cookie = "l11_pair_reader"

def digest(data):
    return hashlib.sha256(data).hexdigest()

def load_material(code):
    block = "R29-8-" + code.upper()
    rights = Path("fixture.json").read_bytes()
    if digest(rights) != "61b695be0dccaba69264b4acd0858ae95cc8852bd87425fd98dcf8b2afeb17b9":
        raise RuntimeError("rights fixture changed")
    binding = next(x for x in json.loads(rights)["block_bindings"] if x["block_id"] == block)
    draft = json.loads(Path(code + ".json").read_text())
    body = Path(code + ".txt").read_bytes()
    if (draft["block"] != block or digest(body) != binding["block_sha256"]
            or draft["body_hash"] != digest(body)
            or [s["digest"] for s in draft["sources"]] != binding["nist_fragment_sha256"]
            or draft["source_hash"] != json.loads(rights)["input_sha256"]["nist_html"]):
        raise RuntimeError("source binding changed")
    return draft, body.decode()

materials = {code: load_material(code) for code in groups["pair"]}

@contextmanager
def transaction():
    conn = sqlite3.connect("export.sqlite", timeout=8)
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
    finally:
        conn.close()

with transaction() as db:
    db.execute("CREATE TABLE IF NOT EXISTS grants(reader TEXT, block TEXT, version TEXT, display INTEGER, export INTEGER, PRIMARY KEY(reader,block,version))")
    db.execute("CREATE TABLE IF NOT EXISTS tickets(ticket TEXT PRIMARY KEY, reader TEXT, bundle TEXT, versions TEXT)")

@app.middleware("http")
async def local(req, call):
    if req.headers.get("host") != "localhost:43032" or (req.method == "POST" and req.headers.get("origin") != origin):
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
    if row is None or not row[0]:
        raise HTTPException(404, "这段正文当前不可访问")
    return reader, bool(row[1])

@app.post("/enter")
def enter(req: Request):
    with transaction() as db:
        if req.cookies.get(cookie):
            grant(db,req,"c1")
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
                for code in groups["pair"]}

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
        ticket = secrets.token_urlsafe(32)
        db.execute("INSERT INTO tickets VALUES(?,?,?,?)", (digest(ticket.encode()), reader, bundle, versions))
    return {"url": "/download/" + ticket}

@app.get("/download/{ticket}")
def download(ticket: str, req: Request):
    with transaction() as db:
        row = db.execute("SELECT bundle,versions FROM tickets WHERE ticket=? AND reader=?",
                         (digest(ticket.encode()), digest(req.cookies.get(cookie,"").encode()))).fetchone()
        if not row:
            raise HTTPException(404)
        _, versions = check_bundle(db, req, row[0], 404)
        if versions != row[1]:
            raise HTTPException(404)
        payload = {"主题": "设备维护", "用途": "隔离试用", "段落": [article(code) for code in groups[row[0]]]}
    return Response(json.dumps(payload, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="maintenance-{row[0]}.json"'})

@app.post("/withdraw-second")
def withdraw(req: Request):
    draft, _ = materials["c2"]
    with transaction() as db:
        reader, _ = grant(db, req, "c2")
        db.execute("UPDATE grants SET export=0 WHERE reader=? AND block=? AND version=?",
                   (reader, draft["block"], draft["body_hash"]))
    return {"export": False}
