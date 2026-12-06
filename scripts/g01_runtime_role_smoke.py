"""Disposable non-owner runtime probe after migrator seed smoke."""
import hashlib
import json
import os

from ptbe.db import Database
from ptbe.g01_dualstore_experiment import append_grant_event, revoke_credential
from ptbe.source_use_decisions import decide as legacy_decide
from ptbe.source_use_read import evaluate_source_use
from ptbe.source_use_decisions import digest


assert os.environ.get('PTBE_ROLE_TEST_DISPOSABLE') == '1'
db = Database(os.environ['PTBE_DATABASE_URL'], mode='runtime')
with db.connection() as conn:
    assert conn.execute('SELECT current_user AS name').fetchone()['name'] == 'pt2_runtime'
    link = conn.execute("SELECT c.id FROM kb_source_rights_credentials c JOIN "
                        "kb_source_version_records v ON v.id=c.version_id WHERE "
                        "v.package_id='G01-SYN' AND c.use_code='link' AND c.revoked_at IS NULL").fetchone()
    source = conn.execute("SELECT payload_json FROM kb_staging_records WHERE "
                          "package_id='NEXT-PKG' AND kind='sources' AND code='SYN-S1'").fetchone()
    assert link and source
    source_sha = digest(json.loads(source['payload_json']))

seq = append_grant_event(db, 'admin', 'admin-session', 'reviewer', 'domain-a',
                         'grant', 'synthetic-runtime', 'synthetic runtime grant',
                         request_id='runtime-grant', idempotency_key='runtime-grant')
revoke_credential(db, 'reviewer', 'reviewer-session', link['id'],
                  'synthetic runtime revoke', request_id='runtime-revoke',
                  idempotency_key='runtime-revoke')
result = evaluate_source_use(db, 'G01-SYN', 'SYN-S1', 'link',
                             'reviewer', 'reviewer-session', True)
assert not result.allowed

payload = {
    'expected_digest': '4'*64, 'expected_base_package_id': 'LEGACY-PKG',
    'expected_base_digest_sha256': '3'*64, 'expected_base_package_version': 'v0.5',
    'source_code': 'SYN-S1', 'expected_source_record_sha256': source_sha,
    'source_version_ref': 'work-id', 'use_code': 'link', 'decision': 'deny',
    'authority_evidence_refs': [{'authority_ref': 'synthetic-only',
        'locator': 'archive://synthetic-rights', 'source_locator': 'archive://synthetic',
        'use_code': 'link', 'source_version_ref': 'work-id'}],
    'reason': 'synthetic legacy runtime deny', 'expected_current_decision_id': None,
    'valid_until': None
}
old = legacy_decide(db, 'NEXT-PKG', 'reviewer',
                    hashlib.sha256(b'reviewer-session').hexdigest(), payload,
                    'runtime-legacy')
assert old['decision'] == 'deny'

negatives = {
    'create_table': 'CREATE TABLE public.g01_forbidden(id integer)',
    'ledger_update': "UPDATE schema_migrations SET checksum=checksum WHERE version='016_g01_review_audit'",
    'package_update': "UPDATE kb_staging_packages SET state=state WHERE package_id='G01-SYN'",
    'package_for_update': "SELECT package_id FROM kb_staging_packages WHERE package_id='G01-SYN' FOR UPDATE",
    'public_insert': "INSERT INTO concepts(id,domain_code,required_level,status,published_revision_id) VALUES ('forbidden','domain-a',1,'published','x')"
}
rejected = {}
for name, sql in negatives.items():
    with db.connection() as conn:
        conn.execute('BEGIN')
        try:
            conn.execute(sql)
        except Exception as exc:
            rejected[name] = getattr(exc, 'sqlstate', None)
            conn.rollback()
        else:
            conn.rollback()
            raise AssertionError(name + ' permitted')
assert set(rejected.values()) == {'42501'}, rejected
with db.connection() as conn:
    assert conn.execute('SELECT count(*) AS n FROM schema_migrations').fetchone()['n'] == 16
    assert sum(conn.execute('SELECT count(*) AS n FROM ' + name).fetchone()['n']
               for name in ('concepts', 'relations', 'sources')) == 0
print(json.dumps({'status': 'ok', 'ledger': 16, 'runtime_non_owner': True,
                  'service_role_event': isinstance(seq, int), 'credential_revoke': True,
                  'next_read_allowed': result.allowed, 'legacy_post_compatible': True,
                  'denied_sqlstate': rejected, 'public_rows': 0}, sort_keys=True))
