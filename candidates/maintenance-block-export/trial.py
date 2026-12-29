"""One-block, loopback-only export trial. Rights and tickets belong to a test reader."""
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
origin = "http://localhost:43031"
block = "R29-8-C1"
cookie = "l11_c1_reader"

def digest(data):
    return hashlib.sha256(data).hexdigest()

def load_material():
    rights = Path("fixture.json").read_bytes()
    if digest(rights) != "61b695be0dccaba69264b4acd0858ae95cc8852bd87425fd98dcf8b2afeb17b9":
        raise RuntimeError("rights fixture changed")
    binding = next(x for x in json.loads(rights)["block_bindings"] if x["block_id"] == block)
    draft = json.loads(Path("draft.json").read_text())
    body = Path("body.txt").read_bytes()
    if (draft["block"] != block or digest(body) != binding["block_sha256"]
            or draft["body_hash"] != digest(body)
            or [s["digest"] for s in draft["sources"]] != binding["nist_fragment_sha256"]
            or draft["source_hash"] != json.loads(rights)["input_sha256"]["nist_html"]):
        raise RuntimeError("source binding changed")
    return draft, body.decode()

draft, body = load_material()
version = draft["body_hash"]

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
    db.execute("CREATE TABLE IF NOT EXISTS tickets(ticket TEXT PRIMARY KEY, reader TEXT, block TEXT, version TEXT)")

@app.middleware("http")
async def local(req, call):
    if req.headers.get("host") != "localhost:43031" or (req.method == "POST" and req.headers.get("origin") != origin):
        return Response(status_code=403)
    response = await call(req)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response

@app.get("/")
@app.get("/tree/maintenance/c1")
def page():
    return FileResponse("index.html")

def grant(db, req):
    reader = digest(req.cookies.get(cookie, "").encode())
    row = db.execute("SELECT display,export FROM grants WHERE reader=? AND block=? AND version=?", (reader,block,version)).fetchone()
    if row is None or not row[0]:
        raise HTTPException(404, "这段正文当前不可访问")
    return reader, bool(row[1])

@app.post("/enter")
def enter(req: Request):
    with transaction() as db:
        if req.cookies.get(cookie):
            grant(db,req)
            return {"ready": True}
        token = secrets.token_urlsafe(32)
        db.execute("INSERT INTO grants VALUES(?,?,?,1,1)", (digest(token.encode()),block,version))
    response = JSONResponse({"ready": True})
    response.set_cookie(cookie,token,httponly=True,samesite="strict")
    return response

@app.get("/block")
def read(req: Request):
    with transaction() as db:
        _, export = grant(db,req)
    return dict(title=draft["title"],body=body,export=export,version=draft["version"],source=draft["source_url"],
                fragments=[s["term"] for s in draft["sources"]])

@app.post("/export")
def issue(req: Request):
    with transaction() as db:
        reader, export = grant(db,req)
        if not export:
            raise HTTPException(403, "本段导出权限已撤回")
        ticket = secrets.token_urlsafe(32)
        db.execute("INSERT INTO tickets VALUES(?,?,?,?)",(digest(ticket.encode()),reader,block,version))
    return {"url": "/download/"+ticket}

@app.get("/download/{ticket}")
def download(ticket: str, req: Request):
    with transaction() as db:
        reader, export = grant(db,req)
        match = db.execute("SELECT 1 FROM tickets WHERE ticket=? AND reader=? AND block=? AND version=?",
                           (digest(ticket.encode()),reader,block,version)).fetchone()
        if not match or not export:
            return Response("此下载链接已失效或不可访问。",status_code=404,media_type="text/plain")
        payload = {"段落":block,"标题":draft["title"],"原创版本":draft["version"],"正文":body,
                   "正文摘要":version,"参考来源":{"机构":"NIST","网址":draft["source_url"],"版本":draft["source_version"],
                   "来源摘要":draft["source_hash"],"片段":draft["sources"]},"用途":"隔离试用 · 单段导出"}
    return Response(json.dumps(payload,ensure_ascii=False,indent=2),media_type="application/json",
                    headers={"Content-Disposition":'attachment; filename="maintenance-C1.json"'})

@app.post("/withdraw")
def withdraw(req: Request):
    with transaction() as db:
        reader,_ = grant(db,req)
        db.execute("UPDATE grants SET export=0 WHERE reader=? AND block=? AND version=?",(reader,block,version))
    return {"export":False}
