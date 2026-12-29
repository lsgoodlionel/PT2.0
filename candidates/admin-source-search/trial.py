"""Administrator retrieval trial. Store checkpoints, decisions and audit events atomically."""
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
batch='pep257:'+source_hash+':summary-v1'
def sha(b):return hashlib.sha256(b).hexdigest()
def load_index():
    data=Path('catalog.json').read_bytes()
    if sha(data)!='400edab92d152f3f834d4b345433cc60c7e50ce0866cd72be24b93195a66a917':
        raise ValueError('检索索引与快照不符')
    return json.loads(data)
index=load_index()
def lookup(q):
    tokens=q.lower().replace('文档字符串','docstring').split()
    return [r for r in index['rows'] if tokens and all(t in ('pep '+str(r['number'])+' '+r['title'].lower()) for t in tokens)][:25]
def extract(data=None):
    raw=Path('pep-0257.rst').read_bytes() if data is None else data
    if sha(raw)!=source_hash:raise ValueError('源副本摘要不符')
    lines=raw.decode().splitlines()
    if 'placed in the public domain' not in lines[282]:raise ValueError('许可定位不符')
    return [dict(span=f'L{a}-L{b}',raw='\n'.join(lines[a-1:b]),href=frozen+f'#L{a}-L{b}') for a,b in ((46,48),(128,132))]
def transform(parts):
    specs=[('first statement','文档字符串的位置','模块、函数、类或方法定义中的第一条语句若为字符串字面量，它会成为该对象的 __doc__。'),
           ('followed by a blank line','多行说明的结构','先用一行概括要点，空一行后再展开说明。摘要可供索引工具使用。')]
    cards=[]
    for p,(term,label,summary) in zip(parts,specs,strict=True):
        if term not in ' '.join(p['raw'].split()):raise ValueError('原段不支持提取规则')
        cards.append(dict(title=label,text=summary,span=p['span'],href=p['href']))
    return cards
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
    db.execute('CREATE TABLE IF NOT EXISTS imported_sets(digest TEXT PRIMARY KEY,source TEXT NOT NULL,rule TEXT NOT NULL,payload TEXT NOT NULL,UNIQUE(source,rule))')
    db.execute('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,state TEXT,checkpoint TEXT,result TEXT,digest TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,job TEXT,actor TEXT,action TEXT,detail TEXT,at TEXT DEFAULT CURRENT_TIMESTAMP)')
    db.execute('CREATE TABLE IF NOT EXISTS identities(token TEXT PRIMARY KEY,role TEXT,actor TEXT)')
def event(db,job,actor,action,detail):
    db.execute('INSERT INTO events(job,actor,action,detail) VALUES(?,?,?,?)',(job,actor,action,detail))
def who(db,req):
    row=db.execute('SELECT role,actor FROM identities WHERE token=?',(sha(req.cookies.get('l10_search','').encode()),)).fetchone()
    return tuple(row) if row else ('reader','读者')
@app.middleware('http')
async def local(req,call):
    if req.headers.get('host')!='localhost:43026' or (req.method=='POST' and req.headers.get('origin')!='http://localhost:43026'):
        return JSONResponse({},403)
    response=await call(req)
    response.headers['Cache-Control']='no-store'
    return response
@app.get('/')
def home():return FileResponse('index.html')
roles={'editor':'试用检索管理员','professional':'程序设计试用审核员','admin':'独立试用管理员'}
@app.post('/role/{role}')
def switch(role:str):
    if role not in roles:raise HTTPException(404)
    token=secrets.token_urlsafe(32)
    with txn() as db:db.execute('INSERT INTO identities VALUES(?,?,?)',(sha(token.encode()),role,roles[role]))
    out=JSONResponse({'actor':roles[role]})
    out.set_cookie('l10_search',token,httponly=True,samesite='strict')
    return out
@app.get('/search')
def search(q:str='docstring'):
    return dict(rows=lookup(q),at=index['at'],count=len(index['rows']))
@app.get('/original')
def original():
    return dict(parts=extract(),hash=source_hash,revision=revision,official=official,frozen=frozen,rights=frozen+'#L280-L283')
@app.get('/record')
def record(req:Request):
    with txn() as db:
        role,actor=who(db,req)
        row=db.execute('SELECT * FROM jobs WHERE id=?',(batch,)).fetchone()
        events=db.execute('SELECT actor,action,detail,at FROM events WHERE job=? ORDER BY id',(batch,)).fetchall()
        return dict(role=role,actor=actor,state=row['state'] if row else 'new',digest=row['digest'] if row else '',cards=json.loads(row['result']) if row and row['result'] else [],events=[dict(v) for v in events])
class Command(BaseModel):
    action:str
    q:str=''
    number:int=257
    digest:str=''
@app.post('/command')
def command(req:Request,cmd:Command):
    with txn() as db:
        role,actor=who(db,req)
        row=db.execute('SELECT * FROM jobs WHERE id=?',(batch,)).fetchone()
        if cmd.action=='select':
            if role!='editor':raise HTTPException(403)
            if cmd.number!=257 or not any(r['number']==257 for r in lookup(cmd.q)):raise HTTPException(422)
            parts=extract()
            if row:return dict(inserted=0)
            db.execute("INSERT INTO jobs VALUES(?,'selected',?,NULL,NULL)",(batch,json.dumps(parts)))
            event(db,batch,actor,'选定来源',f'官方索引检索「{cmd.q[:120]}」，选定 PEP 257，锁定正文与许可声明，保存两处原文检查点。')
            return dict(inserted=1)
        if not row:raise HTTPException(409)
        if cmd.action in ('process','fault','resume'):
            if role!='editor':raise HTTPException(403)
            if row['state']!=('failed' if cmd.action=='resume' else 'selected'):raise HTTPException(409)
            try:
                raw=Path('pep-0257.rst').read_bytes()
                # Fault exercise truncates only the working bytes. The pinned original stays intact.
                parts=extract(raw[:-32] if cmd.action=='fault' else raw)
                if parts!=json.loads(row['checkpoint']):raise ValueError('检查点不一致')
                cards=transform(parts)
            except (OSError,ValueError):
                db.execute("UPDATE jobs SET state='failed' WHERE id=?",(batch,))
                event(db,batch,actor,'加工中断','工作副本校验失败，未写入加工结果；保留已选来源和检查点。')
                return {'state':'failed'}
            result=json.dumps(cards,sort_keys=True,ensure_ascii=False)
            digest=sha((batch+result).encode())
            db.execute("UPDATE jobs SET state='professional',result=?,digest=? WHERE id=?",(result,digest,batch))
            event(db,batch,actor,'恢复并生成候选' if cmd.action=='resume' else '生成候选','按固定版本核回两处检查点，生成两项附原文行号的中文整理。')
            return {'state':'professional'}
        if cmd.action not in ('approve','reject') or role!=row['state'] or role not in ('professional','admin'):raise HTTPException(403)
        if not cmd.digest or cmd.digest!=row['digest']:raise HTTPException(409)
        extract()
        state='returned' if cmd.action=='reject' else ('admin' if role=='professional' else 'approved')
        db.execute('UPDATE jobs SET state=? WHERE id=?',(state,batch))
        event(db,batch,actor,'认可结论' if cmd.action=='approve' else '退回','复核语义与行号。' if role=='professional' else '复核作者许可、版本和隔离展示范围。')
        return {'state':state}
