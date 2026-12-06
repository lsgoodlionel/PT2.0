"""Disposable two-connection old/new lock waiting probe on existing synthetic A/B."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import json
import os

from fastapi.testclient import TestClient
from ptbe.app import create_app
from ptbe.db import Database
from ptbe.g01_dualstore_experiment import WriteRejected, bound_allow
from ptbe.source_use_decisions import digest

assert os.environ.get('PTBE_ROLE_TEST_DISPOSABLE') == '1'
db = Database(os.environ['PTBE_DATABASE_URL'], mode='runtime')
with db.connection() as conn:
    source_json = conn.execute("SELECT payload_json FROM kb_staging_records WHERE package_id='RUNTIME-A' AND kind='sources' AND code='SYN-S1'").fetchone()['payload_json']
source_sha = digest(json.loads(source_json))
os.environ['PTBE_G01_READWRITE_CANDIDATE'] = '1'
os.environ['PTBE_G01_WRITE_CANDIDATE'] = '1'
os.environ['APP_ENV'] = 'test'
client = TestClient(create_app(os.environ['PTBE_DATABASE_URL']))
client.cookies.set('pt_session', 'reviewer-session')
client.cookies.set('pt_csrf', 'csrf')

def old_writer():
    payload = {'expected_digest': '6'*64, 'expected_base_package_id': 'RUNTIME-A',
               'expected_base_digest_sha256': '5'*64, 'expected_base_package_version': 'v0.7',
               'source_code': 'SYN-S1', 'expected_source_record_sha256': source_sha,
               'source_version_ref': 'work-id', 'use_code': 'link', 'decision': 'deny',
               'authority_evidence_refs': [{'authority_ref': 'synthetic-only',
                   'locator': 'archive://synthetic-rights', 'source_locator': 'archive://synthetic',
                   'use_code': 'link', 'source_version_ref': 'work-id'}],
               'reason': 'synthetic locked old', 'expected_current_decision_id': None,
               'valid_until': None}
    response = client.post('/api/v1/ops/kb/packages/RUNTIME-B/source-use-decisions',
                           json=payload, headers={'Origin': 'http://testserver',
                           'X-CSRF-Token': 'csrf', 'Idempotency-Key': 'runtime-wait-old'})
    return response.status_code

def new_writer():
    with db.connection() as conn:
        version = conn.execute("SELECT id FROM kb_source_version_records WHERE package_id='RUNTIME-A' LIMIT 1").fetchone()['id']
        credential = conn.execute("SELECT c.id FROM kb_source_rights_credentials c JOIN kb_source_version_records v ON v.id=c.version_id WHERE v.package_id='RUNTIME-A' LIMIT 1").fetchone()['id']
    try:
        bound_allow(db, 'RUNTIME-A', 'SYN-S1', 'link', 'reviewer', 'reviewer-session',
                    expected_digest='5'*64, expected_base_id='NEXT-PKG',
                    expected_base_digest='4'*64, expected_base_version='v0.6',
                    expected_source_sha=source_sha,
                    version_id=version, credential_id=credential, expected_tip_id=None,
                    conflict_declaration='no_conflict', reason='synthetic locked new',
                    request_id='runtime-wait-new', idempotency_key='runtime-wait-new')
    except WriteRejected as exc:
        return str(exc)
    raise AssertionError('new writer unexpectedly committed')

def verify_wait(package_id, writer):
    started = Event()
    with db.connection() as holder, ThreadPoolExecutor(max_workers=1) as pool:
        holder.execute('BEGIN')
        holder.execute('SELECT pg_advisory_xact_lock(hashtextextended(?,0))',
                       ('pt2:g01-package:' + package_id,))
        def work():
            started.set()
            return writer()
        future = pool.submit(work)
        assert started.wait(2)
        try:
            future.result(timeout=0.2)
        except TimeoutError:
            pass
        else:
            raise AssertionError('writer did not wait for package lock')
        holder.rollback()
        return future.result(timeout=5)

assert verify_wait('RUNTIME-B', old_writer) == 409
assert verify_wait('RUNTIME-A', new_writer) == 'decision_conflict'
print('old_and_new_waited_on_exact_package_lock; both CAS conflicts preserved')
