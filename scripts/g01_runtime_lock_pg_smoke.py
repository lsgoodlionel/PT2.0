"""Disposable non-owner old/new 012/G01 package lock and CAS probe."""
import hashlib
import json
import os

from fastapi.testclient import TestClient

from ptbe.app import create_app
from ptbe.db import Database
from ptbe.g01_dualstore_experiment import WriteRejected, bound_allow, record_review
from ptbe.source_use_decisions import canonical, digest


assert os.environ.get('PTBE_ROLE_TEST_DISPOSABLE') == '1'
runtime = Database(os.environ['PTBE_DATABASE_URL'], mode='runtime')
migrator = Database(os.environ['PTBE_MIGRATOR_TEST_URL'], mode='runtime')
with migrator.transaction() as conn:
    source = json.loads(conn.execute("SELECT payload_json FROM kb_staging_records WHERE "
        "package_id='G01-SYN' AND kind='sources' AND code='SYN-S1'").fetchone()['payload_json'])
    for package_id, package_sha, version, base_id, base_sha, base_version in (
        ('RUNTIME-A','5'*64,'v0.7','NEXT-PKG','4'*64,'v0.6'),
        ('RUNTIME-B','6'*64,'v0.8','RUNTIME-A','5'*64,'v0.7')):
        manifest={'package_version':version,'digest_sha256':package_sha,
                  'base_package_id':base_id,'base_digest_sha256':base_sha,
                  'base_package_version':base_version}
        conn.execute('INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)',
                     (package_id,package_sha,canonical(manifest),'candidate_unreviewed',
                      '2026-12-05T00:00:00Z'))
        conn.execute('INSERT INTO kb_staging_records VALUES (?,?,?,?,?)',
                     (package_id,'sources',0,'SYN-S1',canonical(source)))
        conn.execute('INSERT INTO kb_staging_records VALUES (?,?,?,?,?)',
                     (package_id,'concepts',0,'SYN-C1',canonical({'code':'SYN-C1',
                      'domain_codes':['domain-a'],'source_codes':['SYN-S1']})))
        conn.execute('INSERT INTO kb_package_review_sessions VALUES (?,?,?,?,?,?)',
                     (package_id,package_sha,'author','["domain-a"]',
                      'pending_professional','2026-12-05T00:00:00Z'))
source_sha=digest(source)

def legacy_body(package_sha,base_id,base_sha,base_version):
    return {'expected_digest':package_sha,'expected_base_package_id':base_id,
            'expected_base_digest_sha256':base_sha,'expected_base_package_version':base_version,
            'source_code':'SYN-S1','expected_source_record_sha256':source_sha,
            'source_version_ref':'work-id','use_code':'link','decision':'deny',
            'authority_evidence_refs':[{'authority_ref':'synthetic-only',
                'locator':'archive://synthetic-rights','source_locator':'archive://synthetic',
                'use_code':'link','source_version_ref':'work-id'}],
            'reason':'synthetic legacy deny','expected_current_decision_id':None,
            'valid_until':None}

def approve_pair(package_id,package_sha,label):
    common=dict(expected_digest=package_sha,expected_source_sha=source_sha,
                conflict_declaration='no_conflict',reason='synthetic '+label)
    version=record_review(runtime,package_id,'SYN-S1','version','approve',
        {'source_version_ref':'work-v1','version_locator':'archive://synthetic-v1',
         'content_sha256':'c'*64,'version_proof_sha256':'d'*64},
        'reviewer','reviewer-session',request_id='runtime-'+label+'-version',
        idempotency_key='runtime-'+label+'-version',**common)['target_id']
    credential=record_review(runtime,package_id,'SYN-S1','credential','approve',
        {'version_id':version,'use_code':'link','material_scope':'pages-1-2',
         'channel':'public-site','territory':'CN','evidence_sha256':'1'*64,
         'rights_holder':'synthetic-holder','document_locator':'archive://synthetic-link',
         'document_sha256':'2'*64,'valid_from':'2026-12-01T00:00:00Z'},
        'reviewer','reviewer-session',request_id='runtime-'+label+'-credential',
        idempotency_key='runtime-'+label+'-credential',**common)['target_id']
    return version,credential

with runtime.connection() as first, runtime.connection() as second:
    first.execute('BEGIN')
    first.execute('SELECT pg_advisory_xact_lock(hashtextextended(?,0))',
                  ('pt2:g01-package:RUNTIME-A',))
    first.execute("SELECT package_id FROM kb_staging_packages WHERE package_id='RUNTIME-A'")
    second.execute('BEGIN')
    same=second.execute('SELECT pg_try_advisory_xact_lock(hashtextextended(?,0)) AS acquired',
                        ('pt2:g01-package:RUNTIME-A',)).fetchone()['acquired']
    different=second.execute('SELECT pg_try_advisory_xact_lock(hashtextextended(?,0)) AS acquired',
                             ('pt2:g01-package:RUNTIME-B',)).fetchone()['acquired']
    assert same is False and different is True
    second.rollback(); first.rollback()

os.environ['PTBE_SOURCE_READ_CANDIDATE']='1'
os.environ['PTBE_G01_READWRITE_CANDIDATE']='1'
os.environ['PTBE_G01_WRITE_CANDIDATE']='1'
os.environ['APP_ENV']='test'
client=TestClient(create_app(os.environ['PTBE_DATABASE_URL']))
client.cookies.set('pt_session','reviewer-session')
client.cookies.set('pt_csrf','csrf')
headers={'Origin':'http://testserver','X-CSRF-Token':'csrf','Idempotency-Key':'runtime-old-b'}
old_path='/api/v1/ops/kb/packages/RUNTIME-B/source-use-decisions'
old=client.post(old_path,json=legacy_body('6'*64,'RUNTIME-A','5'*64,'v0.7'),headers=headers)
assert old.status_code==201, (old.status_code,old.json())
replay=client.post(old_path,json=legacy_body('6'*64,'RUNTIME-A','5'*64,'v0.7'),headers=headers)
assert replay.status_code==201 and replay.json()==old.json()
b_version,b_credential=approve_pair('RUNTIME-B','6'*64,'b')
try:
    bound_allow(runtime,'RUNTIME-B','SYN-S1','link','reviewer','reviewer-session',
        expected_digest='6'*64,expected_base_id='RUNTIME-A',expected_base_digest='5'*64,
        expected_base_version='v0.7',expected_source_sha=source_sha,version_id=b_version,
        credential_id=b_credential,expected_tip_id=old.json()['decision_id'],
        conflict_declaration='no_conflict',reason='synthetic b',
        request_id='runtime-b-bound',idempotency_key='runtime-b-bound')
    raise AssertionError('old root upgraded')
except WriteRejected as exc:
    assert 'legacy_or_existing_chain' in str(exc)

a_version,a_credential=approve_pair('RUNTIME-A','5'*64,'a')
new=bound_allow(runtime,'RUNTIME-A','SYN-S1','link','reviewer','reviewer-session',
    expected_digest='5'*64,expected_base_id='NEXT-PKG',expected_base_digest='4'*64,
    expected_base_version='v0.6',expected_source_sha=source_sha,version_id=a_version,
    credential_id=a_credential,expected_tip_id=None,conflict_declaration='no_conflict',
    reason='synthetic a',request_id='runtime-a-bound',idempotency_key='runtime-a-bound')
assert new['allowed']
headers['Idempotency-Key']='runtime-old-a'
conflict=client.post('/api/v1/ops/kb/packages/RUNTIME-A/source-use-decisions',
    json=legacy_body('5'*64,'NEXT-PKG','4'*64,'v0.6'),headers=headers)
assert conflict.status_code==409 and conflict.json()['error']['code']=='REVIEW_CONFLICT'
with runtime.connection() as conn:
    assert conn.execute("SELECT count(*) AS n FROM kb_source_use_decisions WHERE package_id='RUNTIME-A'").fetchone()['n']==1
    assert conn.execute("SELECT count(*) AS n FROM kb_source_use_decisions WHERE package_id='RUNTIME-B'").fetchone()['n']==1
print(json.dumps({'status':'ok','same_package_try_lock':same,
                  'different_package_try_lock':different,'legacy_http_status':old.status_code,
                  'legacy_replay_same':True,'old_root_not_upgraded':True,
                  'new_root_old_cas_status':conflict.status_code,'public_publish':False},sort_keys=True))
