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
name='localeDisplayNames.json'
revision='7d2b9cb11cec08f4d333ad73209deb3df0711c3b'
source_hash='98d5fb6979ce7468189997a2b9112a0e00f5755a54114cb27fc431312f86658e'
url='https://github.com/unicode-org/cldr-json/blob/'+revision+'/'
location='cldr-json/cldr-localenames-full/main/zh/'+name
pointer='/main/zh/localeDisplayNames/localeDisplayPattern/'
schema={
    'localePattern':('语言与限定信息','中文','简体'),
    'localeSeparator':('限定信息分隔','简体','中国'),
    'localeKeyTypePattern':('选项与取值','日历','公历'),
}
synced='2026-12-29T04:55:20+00:00'
def sha(data): return hashlib.sha256(data).hexdigest()
def unique(pairs):
    d={}
    for k,v in pairs:
        if k in d: raise ValueError('JSON 成员重名')
        d[k]=v
    return d
def inputs():
    raw=Path(name).read_bytes()
    license=Path('LICENSE').read_bytes()
    if sha(raw)!=source_hash or sha(license)!='220ba0e1c43b99530d2d5bdb892a99dca0989414f51ab695ecd90163eaa1ec3b':
        raise ValueError('固定数据包或许可摘要不符')
    zh=json.loads(raw,object_pairs_hook=unique)['main']['zh']
    patterns=zh['localeDisplayNames']['localeDisplayPattern']
    if zh['identity']['language']!='zh' or set(patterns)!=set(schema):raise ValueError('语言或字段集合不符')
    for value in patterns.values():
        if not isinstance(value,str) or re.findall(r'\{[^}]*\}',value)!=['{0}','{1}']:raise ValueError('模板参数不符')
    return patterns,license.decode()
def extract():
    patterns,_=inputs()
    return [dict(span=k,raw=patterns[k],pointer=pointer+k) for k in schema]
def transform(parts):
    cards=[]
    for part in parts:
        key=part['span']
        label,left,right=schema[key]
        cards.append(dict(label=label,summary=part['raw'].format(left,right),span=key,pointer=part['pointer'],args=[left,right]))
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
def saved_cards(db,digest):
    row=db.execute('SELECT payload FROM imported_sets WHERE digest=?',(digest,)).fetchone()
    return json.loads(row['payload']) if row else []

with txn() as db:
    db.execute('CREATE TABLE IF NOT EXISTS imported_sets(digest TEXT PRIMARY KEY,source TEXT NOT NULL,rule TEXT NOT NULL,payload TEXT NOT NULL,UNIQUE(source,rule))')
    db.execute('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,state TEXT,checkpoint TEXT,result TEXT,digest TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,job TEXT,actor TEXT,action TEXT,detail TEXT,at TEXT DEFAULT CURRENT_TIMESTAMP)')
    db.execute('CREATE TABLE IF NOT EXISTS identities(token TEXT PRIMARY KEY,role TEXT,actor TEXT)')
def event(db,job,actor,action,detail):
    db.execute('INSERT INTO events(job,actor,action,detail) VALUES(?,?,?,?)',(job,actor,action,detail))
def who(db,req):
    row=db.execute('SELECT role,actor FROM identities WHERE token=?',(sha(req.cookies.get('l10_import','').encode()),)).fetchone()
    return tuple(row) if row else ('reader','读者')
@app.middleware('http')
async def local(req,call):
    if req.headers.get('host')!='localhost:43025' or (req.method=='POST' and req.headers.get('origin')!='http://localhost:43025'):
        return JSONResponse({},403)
    response=await call(req)
    response.headers['Cache-Control']='no-store'
    return response
@app.get('/')
def home():return FileResponse('index.html')
@app.get('/source')
def source():
    _,license=inputs()
    return dict(revision=revision,hash=source_hash,href=url+location,license=license,licenseHref=url+'LICENSE',parts=extract(),synced=synced)

roles={'editor':'试用编辑','professional':'本地化试用审核员','admin':'独立试用管理员'}
@app.post('/role/{role}')
def switch(role:str):
    if role not in roles:raise HTTPException(404)
    token=secrets.token_urlsafe(32)
    with txn() as db:db.execute('INSERT INTO identities VALUES(?,?,?)',(sha(token.encode()),role,roles[role]))
    out=JSONResponse({'actor':roles[role]})
    out.set_cookie('l10_import',token,httponly=True,samesite='strict')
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
        return dict(role=role,actor=actor,state=row['state'] if row else 'new',digest=row['digest'] if row else None,cards=saved_cards(db,row['digest']) if row else [],events=[dict(v) for v in events])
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
        if cmd.action in ('process','interrupt','resume','preflight'):
            if role!='editor':raise HTTPException(403)
            if cmd.action=='preflight':
                return {'count':len(extract()),'hash':source_hash}
            if status in ('professional','admin','approved'):
                inputs()
                return {'state':status,'inserted':0,'matched':len(saved_cards(db,row['digest']))}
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
                    event(db,job,actor,'预检通过','核对输入和许可摘要、zh 语言、唯一键及两个占位符。三条映射已写入检查点。')
                if cmd.action=='interrupt':
                    # Exercise actual missing input in the conversion stage, leaving extraction intact.
                    Path('fault-fixture/localeDisplayNames.json').read_bytes()
                cards=transform(parts)
                result=json.dumps(cards,ensure_ascii=False,sort_keys=True)
                digest=sha((source_hash+'|cldr-pattern-v1|'+result).encode())
                db.execute('INSERT INTO imported_sets VALUES(?,?,?,?) ON CONFLICT(source,rule) DO NOTHING',(digest,source_hash,'cldr-pattern-v1',result))
                if saved_cards(db,digest)!=cards:raise ValueError('同版加工结果存在差异')
                db.execute("UPDATE jobs SET state='professional',digest=? WHERE id=?",(digest,job))
                event(db,job,actor,'生成候选' if not row else '从检查点恢复','按原始 JSON 路径生成三项示例，锁定包摘要与加工规则。')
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
        event(db,job,actor,'退回' if new=='returned' else '认可结论',('核对三种格式、参数顺序、中文标点与 JSON 路径。' if role=='professional' else '核对固定版本、Unicode License v3及隔离展示用途。')+' 结果 '+cmd.digest[:12])
        return {'state':new}
