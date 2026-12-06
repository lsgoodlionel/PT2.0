"""Exercise frozen 008 share contract through the isolated nginx/PostgreSQL stack."""
import argparse
from datetime import datetime, timezone
import json
import secrets
import subprocess
from urllib.error import HTTPError
from urllib.request import Request, urlopen

p = argparse.ArgumentParser()
p.add_argument('--base', default='http://127.0.0.1:20981')
a = p.parse_args()
base = a.base.rstrip('/')
config = json.loads(subprocess.check_output(['docker', 'compose', 'config', '--format', 'json'], text=True))
assert config['name'] == 'pt2_share_r10'
assert base == 'http://127.0.0.1:' + str(config['services']['web']['ports'][0]['published'])
suffix = secrets.token_hex(8)
actors = ['syn.share.owner.' + suffix, 'syn.share.reader.' + suffix, 'syn.share.stranger.' + suffix]
sessions = [secrets.token_urlsafe(32) for _ in actors]
csfrs = [secrets.token_urlsafe(32) for _ in actors]
seed = f'ACTORS={actors!r}\nSESSIONS={sessions!r}\nCSFRS={csfrs!r}\n' + '''
from datetime import datetime, timezone
from api.entrypoint import app
db=app.state.database
assert db.postgres
for actor, session, csrf in zip(ACTORS, SESSIONS, CSFRS):
 db.add_password_account(actor, actor+'@example.invalid', 'synthetic-long-password-123', 1)
 with db.transaction() as conn:
  conn.execute('UPDATE accounts SET email_verified_at=? WHERE actor_id=?', (datetime.now(timezone.utc).isoformat(), actor))
 db.add_session(actor, session, csrf, '2099-01-01T00:00:00Z')
'''
subprocess.run(['docker','compose','exec','-T','api','python','-'], input=seed, text=True, check=True, capture_output=True)

def call(user, path, method='GET', payload=None, key=None, csrf=True):
    headers={'Cookie': 'pt_session='+sessions[user]+'; pt_csrf='+csfrs[user]}
    if method!='GET':
        headers['Origin']=base
        if csrf: headers['X-CSRF-Token']=csfrs[user]
        if key: headers['Idempotency-Key']=key
    if payload is not None: headers['Content-Type']='application/json'
    req=Request(base+path, data=json.dumps(payload,ensure_ascii=False).encode() if payload is not None else None,
                headers=headers, method=method)
    try:
        with urlopen(req,timeout=8) as r: return r.status,json.load(r),dict(r.headers)
    except HTTPError as e: return e.code,json.load(e),dict(e.headers)

status, created, _=call(0,'/api/v1/personal-trees','POST',{'title':'私有父级'},'create-'+suffix)
assert status==201
root=created['root_node_id']; tree=created['tree_id']; path='/api/v1/personal-trees/'+tree
nodes=[{'id':root,'title':'私有父级','note':'父级秘密','sort_key':0},
       {'id':'branch-'+suffix,'parent_id':root,'title':'共享分支','note':'分支秘密','sort_key':0,'canvas_x':42},
       {'id':'leaf-'+suffix,'parent_id':'branch-'+suffix,'title':'叶子','note':'叶子秘密','sort_key':0},
       {'id':'sibling-'+suffix,'parent_id':root,'title':'私有兄弟','sort_key':1}]
status,saved,_=call(0,path,'PUT',{'expected_version':1,'title':'私有父级','nodes':nodes},'save-'+suffix)
assert status==200 and saved['version']==2
invite=path+'/shares'
req={'expected_version':2,'branch_root_id':'branch-'+suffix,'recipient_account_id':actors[1], 'allow_copy':True,'allow_export':True}
assert call(0,invite,'POST',req,'missing-csrf-'+suffix,False)[0]==403
assert call(0,invite,'POST',{**req,'expected_version':1},'stale-'+suffix)[0]==409
assert call(2,invite,'POST',req,'foreign-'+suffix)[0]==404
status, grant, _=call(0,invite,'POST',req,'grant-'+suffix)
assert status==201
assert call(0,invite,'POST',req,'grant-'+suffix)[1]['share_id']==grant['share_id']
share='/api/v1/personal-tree-shares/'+grant['share_id']
assert call(2,share)[0]==404
status,view,h=call(1,share)
assert status==200 and h.get('Cache-Control')=='no-store', (status, h.get('Cache-Control'), view.get('error', {}).get('code'))
assert [x['id'] for x in view['nodes']]==['branch-'+suffix,'leaf-'+suffix]
assert view['nodes'][0]['parent_id'] is None
assert all('note' not in x and 'canvas_x' not in x for x in view['nodes'])
assert '秘密' not in json.dumps(view,ensure_ascii=False) and '私有兄弟' not in json.dumps(view,ensure_ascii=False)
assert call(1,share+'/export')[0]==200
status,copied,_=call(1,share+'/copy','POST',key='copy-'+suffix)
assert status==201 and call(1,'/api/v1/personal-trees/'+copied['tree_id'])[0]==200
assert call(1,share+'/copy','POST',key='copy-'+suffix)[1]==copied
assert call(0,share+'/revoke','POST',key='revoke-'+suffix)[0]==200
for method, route in [('GET',share),('GET',share+'/export'),('POST',share+'/copy')]:
    assert call(1,route,method,key='copy-'+suffix if method=='POST' else None)[0]==404
print('Share R10 same-origin PG: invite, fixed branch, private exclusion, copy/export grants, cross-account/CSRF/conflict and revoke passed')
