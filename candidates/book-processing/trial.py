"""Isolated single-book intake. Store checkpoints, decisions and audit events atomically."""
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
name='ch03-01-variables-and-mutability.md'
revision='0dc9b6b273e51160f839868c1b8287a4e4221cec'
source_hash='f8e3bd09891f35846d61ec183508fcd4e88ef3450da1107cb6749eeddc815f60'
url='https://github.com/rust-lang/book/blob/'+revision+'/'
specs=[(3,9,'variables are immutable','默认行为','普通变量绑定默认不可变。'),
       (49,54,'adding `mut` in front of the variable name','显式选择','在变量名前加 mut 可声明可变绑定，也向读者表明这个值可能改变。')]
def sha(b): return hashlib.sha256(b).hexdigest()
def inputs():
    data=Path(name).read_bytes()
    license=Path('LICENSE-MIT').read_bytes()
    notice=Path('COPYRIGHT').read_bytes()
    if (sha(data),sha(license),sha(notice))!=(source_hash,'0621878e61f0d0fda054bcbe02df75192c28bde1ecc8289cbd86aeba2dd72720','5acc946020b533f2ebfbbc87a35e56ab05dd48c269675cf20e289e0357e27fe8'):
        raise ValueError('原件或许可摘要与登记不符')
    return data.decode().splitlines(),license.decode()
def extract():
    lines,_=inputs()
    return [dict(span=f'L{a}-L{b}',raw='\n'.join(lines[a-1:b]),href=url+'src/'+name+f'#L{a}-L{b}') for a,b,*_ in specs]
def transform(parts):
    cards=[]
    for part,(_,_,needle,label,summary) in zip(parts,specs,strict=True):
        if needle not in ' '.join(part['raw'].split()):
            raise ValueError('对应原段找不到术语证据')
        cards.append(dict(label=label,summary=summary,span=part['span'],fragment=sha(part['raw'].encode())))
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
    db.execute('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,state TEXT,checkpoint TEXT,result TEXT,digest TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,job TEXT,actor TEXT,action TEXT,detail TEXT,at TEXT DEFAULT CURRENT_TIMESTAMP)')
    db.execute('CREATE TABLE IF NOT EXISTS identities(token TEXT PRIMARY KEY,role TEXT,actor TEXT)')
def event(db,job,actor,action,detail):
    db.execute('INSERT INTO events(job,actor,action,detail) VALUES(?,?,?,?)',(job,actor,action,detail))
def who(db,req):
    row=db.execute('SELECT role,actor FROM identities WHERE token=?',(sha(req.cookies.get('l10_book','').encode()),)).fetchone()
    return tuple(row) if row else ('reader','读者')
@app.middleware('http')
async def local(req,call):
    if req.headers.get('host')!='localhost:43024' or (req.method=='POST' and req.headers.get('origin')!='http://localhost:43024'):
        return JSONResponse({},403)
    response=await call(req)
    response.headers['Cache-Control']='no-store'
    return response
@app.get('/')
def home():return FileResponse('index.html')
@app.get('/source')
def source():
    _,license=inputs()
    return dict(revision=revision,hash=source_hash,href=url+'src/'+name,license=license,licenseHref=url+'LICENSE-MIT',parts=extract())
roles={'editor':'试用编辑','professional':'程序设计试用审核员','admin':'独立试用管理员'}
@app.post('/role/{role}')
def switch(role:str):
    if role not in roles:raise HTTPException(404)
    token=secrets.token_urlsafe(32)
    with txn() as db:db.execute('INSERT INTO identities VALUES(?,?,?)',(sha(token.encode()),role,roles[role]))
    out=JSONResponse({'actor':roles[role]})
    out.set_cookie('l10_book',token,httponly=True,samesite='strict')
    return out
def valid(job):
    if not re.fullmatch(r'(sample|[a-f0-9]{32})',job):raise HTTPException(404)
@app.get('/job/{job}')
def state(job:str,req:Request):
    valid(job)
    with txn() as db:
        role,actor=who(db,req)
        row=db.execute('SELECT * FROM jobs WHERE id=?',(job,)).fetchone()
        events=db.execute('SELECT actor,action,detail,at FROM events WHERE job=? ORDER BY id',(job,)).fetchall()
        return dict(role=role,actor=actor,state=row['state'] if row else 'new',digest=row['digest'] if row else None,cards=json.loads(row['result']) if row and row['result'] else [],events=[dict(v) for v in events])
class Command(BaseModel):
    action:str
    digest:str=''
@app.post('/job/{job}')
def process(job:str,cmd:Command,req:Request):
    valid(job)
    with txn() as db:
        role,actor=who(db,req)
        row=db.execute('SELECT * FROM jobs WHERE id=?',(job,)).fetchone()
        status=row['state'] if row else 'new'
        if cmd.action in ('process','interrupt','resume'):
            if role!='editor':raise HTTPException(403)
            if status in ('professional','admin','approved'):return {'state':status}
            if cmd.action=='resume' and status!='failed':raise HTTPException(409)
            if status=='returned':raise HTTPException(409)
            if status=='failed' and cmd.action!='resume':raise HTTPException(409)
            try:
                locked=extract()
                if row:
                    parts=json.loads(row['checkpoint']) if row['checkpoint'] else locked
                    if parts!=locked:raise ValueError('检查点与固定原件不一致')
                else:
                    parts=locked
                    db.execute("INSERT INTO jobs VALUES(?,'extract',?,NULL,NULL)",(job,json.dumps(parts)))
                    event(db,job,actor,'抽取完成','固定输入、许可与两处行号校验通过，检查点已保存。')
                if cmd.action=='interrupt':
                    # Exercise actual missing input in the conversion stage, leaving extraction intact.
                    Path('fault-fixture/unavailable.md').read_bytes()
                cards=transform(parts)
                result=json.dumps(cards,ensure_ascii=False,sort_keys=True)
                digest=sha((source_hash+'|book-rules-v1|'+result).encode())
                db.execute("UPDATE jobs SET state='professional',result=?,digest=? WHERE id=?",(result,digest,job))
                event(db,job,actor,'生成候选' if not row else '从检查点恢复','原文定位与加工配置一致，仅生成一组结果。')
            except (OSError,ValueError) as err:
                if not row:
                    db.execute("INSERT OR IGNORE INTO jobs VALUES(?,'failed',NULL,NULL,NULL)",(job,))
                db.execute("UPDATE jobs SET state='failed' WHERE id=?",(job,))
                event(db,job,actor,'加工失败','转换输入不可用或固定摘要校验失败；请核对原件后重试。')
            return {'saved':True}
        if cmd.action not in ('approve','reject') or role!=status or role not in ('professional','admin'):raise HTTPException(403)
        if not cmd.digest or cmd.digest!=row['digest']:raise HTTPException(409)
        inputs()
        new='returned' if cmd.action=='reject' else ('admin' if role=='professional' else 'approved')
        db.execute('UPDATE jobs SET state=? WHERE id=?',(new,job))
        event(db,job,actor,'退回' if new=='returned' else '认可结论',('核对两项绑定规则及逐项原文定位。' if role=='professional' else '核对固定版本、MIT 许可及隔离展示用途。')+' 结果 '+cmd.digest[:12])
        return {'state':new}
