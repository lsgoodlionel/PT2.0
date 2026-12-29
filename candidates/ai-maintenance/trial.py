"""Offline model-assisted maintenance trial. Store checkpoints, decisions and audit events atomically."""
import hashlib
import json
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

assert os.environ.get('APP_ENV')=='test'
app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)

revision='f22614f903cd50d19e5463913fde6d4a17109de0'
source_hash='7db41c5aaea3bfde0463307c72b38d735dc604491cadd059d7f9fe94b8142c0e'
frozen='https://github.com/python/peps/blob/'+revision+'/peps/pep-0257.rst'
official='https://peps.python.org/pep-0257/'
from model import generate,VERSION
def sha(b):return hashlib.sha256(b).hexdigest()
prompt_sha='ed6cddba7ebb74652244cc329c6b664ea1bbfc4e8e57825095e23ad03e1f092f'
model_sha='e7a3adf6a8ba853e2280404d419f70db9584b0b86491742e7eb36cf5f16405f6'
def config():
    raw=Path('prompt.json').read_bytes()
    if sha(raw)!=prompt_sha or sha(Path('model.py').read_bytes())!=model_sha:raise ValueError('模型或提示版本变化')
    return json.loads(raw)
batch=sha(('|'.join([source_hash,VERSION,model_sha,prompt_sha])).encode())
def extract(data=None):
    raw=Path('pep-0257.rst').read_bytes() if data is None else data
    if sha(raw)!=source_hash:raise ValueError('源副本摘要不符')
    lines=raw.decode().splitlines()
    if 'placed in the public domain' not in lines[282]:raise ValueError('许可定位不符')
    return [dict(span=f'L{a}-L{b}',raw='\n'.join(lines[a-1:b]),href=frozen+f'#L{a}-L{b}') for a,b in ((46,48),(128,132))]
def candidate(parts,raw):
    rows=json.loads(raw)
    if not isinstance(rows,list) or len(rows)!=len(parts):raise ValueError('模型输出缺段')
    output=[]
    for part,row in zip(parts,rows,strict=True):
        if row['span']!=part['span'] or not row['excerpt'] or row['excerpt'] not in ' '.join(part['raw'].split()):
            raise ValueError('输出缺少对应原文')
        output.append(dict(span=row['span'],excerpt=row['excerpt'],href=part['href'],
                           basis='已核固定输入中的连续原文和段落行号。定义适用于文档字符串，排版约定仅作编写建议。'))
    return output
@contextmanager
def txn():
    db=sqlite3.connect('trial.sqlite',timeout=8)
    db.row_factory=sqlite3.Row
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            yield db
    finally: db.close()
with txn() as db:
    db.execute('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,state TEXT,checkpoint TEXT,result TEXT,digest TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,job TEXT,actor TEXT,action TEXT,detail TEXT,at TEXT DEFAULT CURRENT_TIMESTAMP)')
    db.execute('CREATE TABLE IF NOT EXISTS identities(token TEXT PRIMARY KEY,role TEXT,actor TEXT)')
def event(db,job,actor,action,detail):
    db.execute('INSERT INTO events(job,actor,action,detail) VALUES(?,?,?,?)',(job,actor,action,detail))
def who(db,req):
    if req.headers.get('host')!='localhost:43030':return ('reader','读者')
    row=db.execute('SELECT role,actor FROM identities WHERE token=?',(sha(req.cookies.get('l10_maint','').encode()),)).fetchone()
    return tuple(row) if row else ('reader','读者')
@app.middleware('http')
async def local(req,call):
    if req.headers.get('host') not in ('localhost:43029','localhost:43030') or (req.method=='POST' and (req.headers.get('host')!='localhost:43030' or req.headers.get('origin')!='http://localhost:43030')):
        return JSONResponse({},403)
    response=await call(req)
    response.headers['Cache-Control']='no-store'
    return response
@app.get('/')
def home():return FileResponse('index.html')
roles={'editor':'维护试用编辑','professional':'程序设计试用审核员','admin':'独立试用管理员'}
@app.post('/role/{role}')
def switch(role:str,req:Request):
    if not secrets.compare_digest(req.headers.get('X-Trial-Operator',''),Path('operator-key').read_text().strip()):raise HTTPException(403)
    if role not in roles:raise HTTPException(404)
    token=secrets.token_urlsafe(32)
    with txn() as db:db.execute('INSERT INTO identities VALUES(?,?,?)',(sha(token.encode()),role,roles[role]))
    out=JSONResponse({'actor':roles[role]})
    out.set_cookie('l10_maint',token,httponly=True,samesite='strict')
    return out
@app.get('/original')
def original():
    return dict(prompt=config(),promptHash=prompt_sha,model=VERSION,modelHash=model_sha,parts=extract(),hash=source_hash,revision=revision,official=official,frozen=frozen,rights=frozen+'#L280-L283')
@app.get('/record')
def record(req:Request):
    with txn() as db:
        role,actor=who(db,req)
        row=db.execute('SELECT * FROM jobs WHERE id=?',(batch,)).fetchone()
        events=db.execute('SELECT actor,action,detail,at FROM events WHERE job=? ORDER BY id',(batch,)).fetchall()
        reviewed=bool(row and row['state']=='approved')
        visible=reviewed or role!='reader'
        return dict(role=role,actor=actor,state=row['state'] if row and visible else 'hidden',
                    digest=(row['digest'] or '') if row and visible else '',cards=json.loads(row['result']) if row and row['result'] and visible else [],
                    events=[dict(v) for v in events] if visible else [])
class Command(BaseModel):
    action:str
    digest:str=''
@app.post('/command')
def command(req:Request,cmd:Command):
    with txn() as db:
        role,actor=who(db,req)
        row=db.execute('SELECT * FROM jobs WHERE id=?',(batch,)).fetchone()
        if cmd.action in ('generate','fault','resume'):
            if role!='editor':raise HTTPException(403)
            prompt=config()
            parts=extract()
            if row and row['result']:return {'inserted':0}
            if (cmd.action=='resume')!=bool(row and row['state']=='failed'):raise HTTPException(409)
            if not row:
                db.execute("INSERT INTO jobs VALUES(?,'selected',?,NULL,NULL)",(batch,json.dumps(parts)))
                event(db,batch,actor,'输入门禁通过','公有领域原件、两处允许输入、离线模型与提示词版本已锁定。')
            elif json.loads(row['checkpoint'])!=parts:raise HTTPException(409)
            raw=generate(parts,prompt)
            try:
                # Fault drill: a truncated model response must never become a candidate.
                cards=candidate(parts,raw[:-1] if cmd.action=='fault' else raw)
            except (ValueError,KeyError,TypeError):
                db.execute("UPDATE jobs SET state='failed' WHERE id=?",(batch,))
                event(db,batch,actor,'模型输出校验失败','输出不完整，候选写入零条；输入检查点保留。')
                return {'state':'failed'}
            result=json.dumps(cards,sort_keys=True)
            digest=sha((batch+result).encode())
            db.execute("UPDATE jobs SET state='professional',result=?,digest=? WHERE id=?",(result,digest,batch))
            event(db,batch,actor,'恢复并生成候选' if row else '生成候选','两段原文逐项比对通过，候选仅在维护视图可读。')
            return {'inserted':1}
        if not row or cmd.action not in ('approve','reject') or role!=row['state'] or role not in ('professional','admin'):raise HTTPException(403)
        if cmd.digest!=row['digest']:raise HTTPException(409)
        extract();config()
        state='returned' if cmd.action=='reject' else ('admin' if role=='professional' else 'approved')
        db.execute('UPDATE jobs SET state=? WHERE id=?',(state,batch))
        event(db,batch,actor,'认可结论' if cmd.action=='approve' else '退回','核对原文跨度、摘录及编写约定边界。' if role=='professional' else '核对离线用途、版本和出处，仅准隔离展示。')
        return {'state':state}
