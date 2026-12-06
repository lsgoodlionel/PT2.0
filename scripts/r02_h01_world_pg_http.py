"""Disposable non-owner H01/world HTTP and privilege probe, with no secret output."""
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import psycopg

from ptbe.db import Database
from ptbe.domain import now
from ptbe.email_activation import CaptureMailSink, invite_account

assert os.environ.get('PTBE_R02_ENG_DISPOSABLE') == '1'
owner_url = os.environ['PTBE_MIGRATOR_TEST_URL']
base = os.environ['PTBE_R02_WEB_URL'].rstrip('/')
capture = Path(os.environ['PTBE_MAIL_CAPTURE'])
db = Database(owner_url, mode='runtime')


def call(path, *, session=None, method='GET', payload=None):
    headers = {'Content-Type': 'application/json'}
    if session:
        headers['Cookie'] = 'pt_session=' + session
    if method == 'POST':
        headers['Origin'] = base
    request = Request(base + path, method=method, headers=headers,
                      data=json.dumps(payload).encode() if payload is not None else None)
    try:
        with urlopen(request, timeout=12) as response:
            return response.status, json.loads(response.read()), response.headers.get('Cache-Control')
    except HTTPError as exc:
        body = exc.read()
        try:
            return exc.code, json.loads(body), exc.headers.get('Cache-Control')
        except ValueError:
            return exc.code, {}, exc.headers.get('Cache-Control')


def expect(path, status, *, session=None, method='GET', payload=None):
    result = call(path, session=session, method=method, payload=payload)
    assert result[0] == status, (path, result[0], status)
    assert result[2] == 'no-store', path
    return result[1]


def ledger():
    with db.connection() as conn:
        rows = conn.execute('SELECT version,checksum,applied_at FROM schema_migrations ORDER BY version').fetchall()
    assert len(rows) == 16
    return hashlib.sha256(repr(rows).encode()).hexdigest()


before = ledger()
session = 'r02-world-reader-session'
db.add_password_account('r02-world-reader', 'r02-world-reader@example.invalid', 'synthetic-only', 3)
with db.transaction() as conn:
    conn.execute('UPDATE accounts SET email_verified_at=? WHERE actor_id=?', (now(), 'r02-world-reader'))
db.add_session('r02-world-reader', session, 'synthetic-csrf', '2099-01-01T00:00:00Z')
db.grant_qualification('r02-world-reader', 'engineering', 3)
db.add_taxonomy('life', '生活合成', 'r02-life-root')
db.add_taxonomy('discipline', '学科合成', 'r02-discipline-root')
db.add_category('r02-life-root', 'R02.L', 'life', None, '生活合成根', 0)
db.add_category('r02-discipline-root', 'R02.D', 'discipline', None, '学科合成根', 0,
                'engineering', 3)
db.add_published_concept('r02-concept', 'engineering', '合成世界节点', '合成正文', 3)
db.place_concept('r02-concept', 'r02-discipline-root')

world_paths = (
    '/api/v1/taxonomies',
    '/api/v1/categories/r02-discipline-root',
    '/api/v1/categories/r02-discipline-root/children',
    '/api/v1/categories/r02-discipline-root/concepts',
    '/api/v1/concepts/r02-concept',
    '/api/v1/concepts/r02-concept/placements',
    '/api/v1/concepts/r02-concept/relations',
    '/api/v1/search?' + urlencode({'q': '合成世界节点', 'kind': 'discipline',
                                  'branch_id': 'r02-discipline-root'}),
)
for path in world_paths:
    expect(path, 200, session=session)
expect('/api/v1/taxonomies', 401)

with psycopg.connect(owner_url, autocommit=True) as owner:
    for label, revoke, restore, path in (
        ('taxonomy_read', 'REVOKE SELECT ON taxonomies FROM pt2_runtime',
         'GRANT SELECT ON taxonomies TO pt2_runtime', world_paths[0]),
        ('placement_read', 'REVOKE SELECT ON concept_placements FROM pt2_runtime',
         'GRANT SELECT ON concept_placements TO pt2_runtime', world_paths[3]),
        ('source_join_read', 'REVOKE SELECT ON concept_sources FROM pt2_runtime',
         'GRANT SELECT ON concept_sources TO pt2_runtime', world_paths[4]),
    ):
        owner.execute(revoke)
        try:
            assert call(path, session=session)[0] == 500, label
            assert call('/api/v1/readiness')[0] == 503, label
        finally:
            owner.execute(restore)
        expect(path, 200, session=session)

    owner.execute("DELETE FROM qualifications WHERE actor_id='r02-world-reader' AND domain_code='engineering'")
    expect('/api/v1/categories/r02-discipline-root', 404, session=session)
    expect('/api/v1/concepts/r02-concept', 404, session=session)
    owner.execute("INSERT INTO qualifications(actor_id,domain_code,level,expires_at) "
                  "VALUES ('r02-world-reader','engineering',3,NULL)")
    expect('/api/v1/categories/r02-discipline-root', 200, session=session)

pending_email = 'r02-pending@example.invalid'
password = 'synthetic-test-password-only'
invite_account(db, pending_email, CaptureMailSink(capture))
with db.transaction() as conn:
    old = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat().replace('+00:00', 'Z')
    conn.execute('UPDATE account_email_challenges SET issued_at=? WHERE actor_id='
                 '(SELECT actor_id FROM accounts WHERE email=?)', (old, pending_email))
expect('/api/v1/auth/resend-activation', 202, method='POST', payload={'email': pending_email})
challenge = json.loads(capture.read_text().splitlines()[-1])['challenge']
with db.connection() as conn:
    row = conn.execute('SELECT a.auth_epoch,c.challenge_hash,c.consumed_at FROM accounts ac '
                       'JOIN actors a ON a.id=ac.actor_id JOIN account_email_challenges c '
                       'ON c.actor_id=a.id WHERE ac.email=?', (pending_email,)).fetchone()
    saved = tuple(row)

with psycopg.connect(owner_url, autocommit=True) as owner:
    owner.execute('REVOKE UPDATE(email_verified_at) ON accounts FROM pt2_runtime')
    try:
        assert call('/api/v1/auth/activate', method='POST', payload={
            'email': pending_email, 'challenge': challenge, 'password': password})[0] == 500
        with db.connection() as conn:
            row = conn.execute('SELECT a.auth_epoch,c.challenge_hash,c.consumed_at FROM accounts ac '
                               'JOIN actors a ON a.id=ac.actor_id JOIN account_email_challenges c '
                               'ON c.actor_id=a.id WHERE ac.email=?', (pending_email,)).fetchone()
            assert tuple(row) == saved
        assert call('/api/v1/readiness')[0] == 503
    finally:
        owner.execute('GRANT UPDATE(email_verified_at) ON accounts TO pt2_runtime')

expect('/api/v1/auth/activate', 200, method='POST', payload={
    'email': pending_email, 'challenge': challenge, 'password': password})
expect('/api/v1/auth/activate', 401, method='POST', payload={
    'email': pending_email, 'challenge': challenge, 'password': password})
assert ledger() == before
ready = call('/api/v1/readiness')
assert ready[0] == 503 and ready[1]['migration_state'] == 'unverified' and ready[2] == 'no-store'
print(json.dumps({'status': 'ok', 'world_routes_positive': len(world_paths),
                  'world_table_permission_negatives': 3, 'qualification_revocation': '404_then_200',
                  'h01_resend': 202, 'h01_missing_column_grant': 500,
                  'h01_failed_transaction_unchanged': True, 'h01_activate': 200,
                  'h01_replay': 401, 'ledger_unchanged': True,
                  'readiness': 503, 'full_app_ready': False}, sort_keys=True))
