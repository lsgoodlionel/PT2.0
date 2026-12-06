"""Disposable PostgreSQL 015 + unnumbered G01 controlled-write smoke."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import time
from threading import Event

from fastapi.testclient import TestClient

from ptbe.app import create_app
from ptbe.db import Database
from ptbe.g01_dualstore_experiment import WriteRejected, append_grant_event, bound_allow, record_review, revoke_credential
from ptbe.source_use_decisions import canonical, digest


def main():
    dsn=os.environ['PTBE_DATABASE_URL']
    db=Database(dsn)
    start='2026-12-01T00:00:00Z'
    source={'code':'SYN-S1','identifier':'work-id','locator':'archive://synthetic',
            'source_version_ref':'work-v1','version_locator':'archive://synthetic-v1',
            'material_scope':'pages-1-2','territory':'CN','license':'declared',
            'use_conditions':'public-site'}
    source_sha=digest(source)
    with db.transaction() as conn:
        for actor in ('author','reviewer','admin'):
            conn.execute('INSERT INTO actors(id) VALUES (?)',(actor,))
            conn.execute('INSERT INTO accounts VALUES (?,?,?,?,?)',
                         (actor,actor+'@example.invalid','unused',start,start))
        conn.execute('INSERT INTO role_grants VALUES (?,?,?,?)',('admin','knowledge_admin','*',None))
        conn.execute('INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)',
                     ('SYN-BASE','b'*64,canonical({'package_version':'v0.3','digest_sha256':'b'*64}),
                      'candidate_unreviewed',start))
        conn.execute('INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)',
                     ('G01-SYN','a'*64,canonical({'package_version':'v0.4','digest_sha256':'a'*64,
                                               'base_package_id':'SYN-BASE','base_digest_sha256':'b'*64,
                                               'base_package_version':'v0.3'}),
                      'candidate_unreviewed',start))
        conn.execute('INSERT INTO kb_staging_records VALUES (?,?,?,?,?)',
                     ('G01-SYN','sources',0,'SYN-S1',canonical(source)))
        conn.execute('INSERT INTO kb_staging_records VALUES (?,?,?,?,?)',
                     ('G01-SYN','concepts',0,'SYN-C1',canonical({'code':'SYN-C1',
                                                                'domain_codes':['domain-a'],
                                                                'source_codes':['SYN-S1']})))
        conn.execute('INSERT INTO kb_package_review_sessions VALUES (?,?,?,?,?,?)',
                     ('G01-SYN','a'*64,'author','["domain-a"]','pending_professional',start))
    db.add_session('admin','admin-session','csrf','2099-01-01T00:00:00Z')
    db.add_session('reviewer','reviewer-session','csrf','2099-01-01T00:00:00Z')
    checks=[]
    def check(value,label):
        assert value,label
        checks.append(label)
    first=append_grant_event(db,'admin','admin-session','reviewer','domain-a','grant',
                             'synthetic-authority','synthetic grant',request_id='req-grant',
                             idempotency_key='idem-grant')
    check(first==1,'grant_and_projection')
    with db.connection() as conn:
        check(conn.execute("SELECT COUNT(*) AS n FROM role_grants WHERE actor_id='reviewer'").fetchone()['n']==1,
              'role_projection_committed')
    rollback_seen=False
    try:
        append_grant_event(db,'admin','admin-session','author','domain-a','grant',
                           'synthetic-authority','synthetic invalid request',
                           request_id='',idempotency_key='idem-bad-grant')
    except WriteRejected:
        rollback_seen=True
    with db.connection() as conn:
        check(rollback_seen and conn.execute("SELECT COUNT(*) AS n FROM role_grants WHERE actor_id='author'").fetchone()['n']==0 and
              conn.execute("SELECT COUNT(*) AS n FROM kb_source_reviewer_grant_events WHERE actor_id='author'").fetchone()['n']==0,
              'grant_projection_rollback_together')
    for outcome in ('reject','needs_material'):
        result=record_review(db,'G01-SYN','SYN-S1','version',outcome,
            {'source_version_ref':'work-v1','synthetic_gap':'missing proof'},
            'reviewer','reviewer-session',expected_digest='a'*64,expected_source_sha=source_sha,
            conflict_declaration='no_conflict',reason='synthetic '+outcome,
            request_id='req-'+outcome,idempotency_key='idem-'+outcome)
        assert result['target_id'] is None
    with db.connection() as conn:
        check(conn.execute("SELECT COUNT(*) AS n FROM kb_source_review_events WHERE outcome IN ('reject','needs_material') AND target_id IS NULL").fetchone()['n']==2 and
              conn.execute("SELECT COUNT(*) AS n FROM kb_source_version_records").fetchone()['n']==0,
              'reject_and_needs_material_no_usable_fact')
    version=record_review(db,'G01-SYN','SYN-S1','version','approve',
                          {'source_version_ref':'work-v1','version_locator':'archive://synthetic-v1',
                           'content_sha256':'c'*64,'version_proof_sha256':'d'*64},
                          'reviewer','reviewer-session',expected_digest='a'*64,
                          expected_source_sha=source_sha,conflict_declaration='no_conflict',
                          reason='synthetic only',request_id='req-version',idempotency_key='idem-version')
    check(bool(version['target_id']),'version_review_written')
    credential=record_review(db,'G01-SYN','SYN-S1','credential','approve',
                             {'version_id':version['target_id'],'use_code':'public_display',
                              'material_scope':'pages-1-2','channel':'public-site','territory':'CN',
                              'evidence_sha256':'e'*64,'rights_holder':'synthetic-holder',
                              'document_locator':'archive://synthetic-rights',
                              'document_sha256':'f'*64,'valid_from':start},
                             'reviewer','reviewer-session',expected_digest='a'*64,
                             expected_source_sha=source_sha,conflict_declaration='no_conflict',
                             reason='synthetic only',request_id='req-credential',
                             idempotency_key='idem-credential')
    check(bool(credential['target_id']),'credential_review_written')
    args=dict(expected_digest='a'*64,expected_base_id='SYN-BASE',expected_base_digest='b'*64,
              expected_base_version='v0.3',expected_source_sha=source_sha,
              version_id=version['target_id'],credential_id=credential['target_id'],
              expected_tip_id=None,conflict_declaration='no_conflict',reason='synthetic decision',
              idempotency_key='idem-decision',request_id='req-decision')
    with ThreadPoolExecutor(max_workers=2) as pool:
        decisions=list(pool.map(lambda _:bound_allow(
            db,'G01-SYN','SYN-S1','public_display','reviewer','reviewer-session',**args),range(2)))
    decision=decisions[0]
    check(decision['allowed'] and not decision['publishable'],'bound_decision')
    with db.connection() as conn:
        check(decisions[0]==decisions[1] and conn.execute(
            "SELECT COUNT(*) AS n FROM kb_source_use_decisions WHERE package_id='G01-SYN'").fetchone()['n']==1,
            'cross_connection_same_key_one_decision')
    os.environ['PTBE_SOURCE_READ_CANDIDATE']='1'
    os.environ['PTBE_G01_READWRITE_CANDIDATE']='1'
    os.environ['PTBE_G01_WRITE_CANDIDATE']='1'
    os.environ['APP_ENV']='test'
    client=TestClient(create_app(dsn))
    client.cookies.set('pt_session','reviewer-session')
    path='/api/v1/ops/kb/packages/G01-SYN/sources/SYN-S1/uses/'
    display=client.get(path+'public_display/eligibility')
    export=client.get(path+'export/eligibility')
    check(display.status_code==200 and display.json()['allowed'] and
          export.status_code==200 and not export.json()['allowed'],'read_use_isolated')
    with db.connection() as conn:
        audit=conn.execute("SELECT request_id,idempotency_key_digest FROM kb_source_write_audit_events WHERE action='source_use.bound_allow'").fetchone()
        check(audit['request_id']=='req-decision' and len(audit['idempotency_key_digest'])==64,
              'audit_request_identity')
        check(conn.execute('SELECT COUNT(*) AS n FROM schema_migrations').fetchone()['n']==16,
              'formal_migrations_001_016_only')
    immutable_blocked=False
    try:
        with db.transaction() as conn:
            conn.execute("UPDATE kb_source_write_audit_events SET reason='rewrite' WHERE action='source_use.bound_allow'")
    except Exception:
        immutable_blocked=True
    check(immutable_blocked,'postgres_audit_update_blocked')
    with ThreadPoolExecutor(max_workers=4) as pool:
        sequences=list(pool.map(lambda n: append_grant_event(
            db,'admin','admin-session','reviewer','domain-a','grant',
            'synthetic-authority-'+str(n),'synthetic grant',request_id='req-thread-'+str(n),
            idempotency_key='idem-thread-'+str(n)),range(4)))
    check(len(set(sequences))==4 and sorted(sequences)==[2,3,4,5],
          'cross_connection_grant_sequence_unique')
    revoke_credential(db,'reviewer','reviewer-session',credential['target_id'],
                      'synthetic revoke',request_id='req-revoke',idempotency_key='idem-revoke')
    check(not client.get(path+'public_display/eligibility').json()['allowed'],
          'revocation_next_read_denied')
    with db.transaction() as conn:
        conn.execute('INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)',
                     ('LEGACY-PKG','3'*64,canonical({'package_version':'v0.5','digest_sha256':'3'*64,
                       'base_package_id':'G01-SYN','base_digest_sha256':'a'*64,
                       'base_package_version':'v0.4'}),'candidate_unreviewed',start))
        conn.execute('INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)',
                     ('NEXT-PKG','4'*64,canonical({'package_version':'v0.6','digest_sha256':'4'*64,
                       'base_package_id':'LEGACY-PKG','base_digest_sha256':'3'*64,
                       'base_package_version':'v0.5'}),'candidate_unreviewed',start))
        for package_id,package_sha in (('LEGACY-PKG','3'*64),('NEXT-PKG','4'*64)):
            conn.execute('INSERT INTO kb_staging_records VALUES (?,?,?,?,?)',
                         (package_id,'sources',0,'SYN-S1',canonical(source)))
            conn.execute('INSERT INTO kb_staging_records VALUES (?,?,?,?,?)',
                         (package_id,'concepts',0,'SYN-C1',canonical({'code':'SYN-C1',
                             'domain_codes':['domain-a'],'source_codes':['SYN-S1']})))
            conn.execute('INSERT INTO kb_package_review_sessions VALUES (?,?,?,?,?,?)',
                         (package_id,package_sha,'author','["domain-a"]','pending_professional',start))
        conn.execute('INSERT INTO kb_source_use_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                     ('legacy','LEGACY-PKG','3'*64,'SYN-S1',source_sha,'work-v1',
                      'public_display','allow','reviewer','[{"authority_ref":"free-text"}]',
                      'legacy',start,None,start,None))
    with db.connection() as conn:
        legacy_before=digest(dict(conn.execute("SELECT * FROM kb_source_use_decisions WHERE id='legacy'").fetchone()))
    legacy_path=path.replace('/G01-SYN/','/LEGACY-PKG/')
    check(not client.get(legacy_path+'public_display/eligibility').json()['allowed'],
          'legacy_012_unbound_denied')
    next_version=record_review(db,'NEXT-PKG','SYN-S1','version','approve',
        {'source_version_ref':'work-v1','version_locator':'archive://synthetic-v1',
         'content_sha256':'c'*64,'version_proof_sha256':'d'*64},
        'reviewer','reviewer-session',expected_digest='4'*64,expected_source_sha=source_sha,
        conflict_declaration='no_conflict',reason='synthetic next',request_id='req-next-version',
        idempotency_key='idem-next-version')
    next_credential=record_review(db,'NEXT-PKG','SYN-S1','credential','approve',
        {'version_id':next_version['target_id'],'use_code':'public_display',
         'material_scope':'pages-1-2','channel':'public-site','territory':'CN',
         'evidence_sha256':'e'*64,'rights_holder':'synthetic-holder',
         'document_locator':'archive://synthetic-rights','document_sha256':'f'*64,
         'valid_from':start},'reviewer','reviewer-session',expected_digest='4'*64,
        expected_source_sha=source_sha,conflict_declaration='no_conflict',
        reason='synthetic next',request_id='req-next-credential',idempotency_key='idem-next-credential')
    bound_allow(db,'NEXT-PKG','SYN-S1','public_display','reviewer','reviewer-session',
        expected_digest='4'*64,expected_base_id='LEGACY-PKG',expected_base_digest='3'*64,
        expected_base_version='v0.5',expected_source_sha=source_sha,
        version_id=next_version['target_id'],credential_id=next_credential['target_id'],
        expected_tip_id=None,conflict_declaration='no_conflict',reason='synthetic next',
        idempotency_key='idem-next-decision',request_id='req-next-decision')
    next_path=path.replace('/G01-SYN/','/NEXT-PKG/')
    check(client.get(next_path+'public_display/eligibility').json()['allowed'] and
          not client.get(legacy_path+'public_display/eligibility').json()['allowed'],
          'new_package_bound_root_old_chain_denied')
    try:
        record_review(db,'NEXT-PKG','SYN-S1','credential','needs_material',
            {'supersedes_target_id':next_credential['target_id'],'use_code':'public_display'},
            'reviewer','reviewer-session',expected_digest='4'*64,expected_source_sha=source_sha,
            conflict_declaration='no_conflict',reason='synthetic rollback',request_id='',
            idempotency_key='idem-next-negative-fail')
        raise AssertionError('negative review with missing audit identity accepted')
    except WriteRejected:
        pass
    with db.connection() as conn:
        check(conn.execute('SELECT revoked_at FROM kb_source_rights_credentials WHERE id=?',
                           (next_credential['target_id'],)).fetchone()['revoked_at'] is None and
              client.get(next_path+'public_display/eligibility').json()['allowed'],
              'negative_audit_failure_atomic_rollback')
    negative=record_review(db,'NEXT-PKG','SYN-S1','credential','needs_material',
        {'supersedes_target_id':next_credential['target_id'],'use_code':'public_display'},
        'reviewer','reviewer-session',expected_digest='4'*64,expected_source_sha=source_sha,
        conflict_declaration='no_conflict',reason='synthetic material missing',
        request_id='req-next-negative',idempotency_key='idem-next-negative')
    with db.connection() as conn:
        check(not client.get(next_path+'public_display/eligibility').json()['allowed'] and
              conn.execute('SELECT revoked_at FROM kb_source_rights_credentials WHERE id=?',
                           (next_credential['target_id'],)).fetchone()['revoked_at'] is not None and
              conn.execute('SELECT supersedes_target_id FROM kb_source_review_events WHERE id=?',
                           (negative['event_id'],)).fetchone()['supersedes_target_id']==next_credential['target_id'],
              'needs_material_event_projection_next_read_denied')
    with db.connection() as conn:
        check(digest(dict(conn.execute("SELECT * FROM kb_source_use_decisions WHERE id='legacy'").fetchone()))==legacy_before,
              'legacy_012_row_unchanged')
    def approved_credential(use_code):
        return record_review(db,'G01-SYN','SYN-S1','credential','approve',
            {'version_id':version['target_id'],'use_code':use_code,'material_scope':'pages-1-2',
             'channel':'public-site','territory':'CN','evidence_sha256':'1'*64,
             'rights_holder':'synthetic-holder','document_locator':'archive://synthetic-'+use_code,
             'document_sha256':'2'*64,'valid_from':start},
            'reviewer','reviewer-session',expected_digest='a'*64,expected_source_sha=source_sha,
            conflict_declaration='no_conflict',reason='synthetic '+use_code,
            request_id='req-'+use_code,idempotency_key='idem-'+use_code)['target_id']
    def race_bound(use_code, credential_id, revoke):
        entered, release=Event(), Event()
        bound_args={**args,'credential_id':credential_id,
                    'request_id':'req-race-'+use_code,'idempotency_key':'idem-race-'+use_code}
        def pause():
            entered.set()
            if not release.wait(5):
                raise AssertionError('race release timeout')
        with ThreadPoolExecutor(max_workers=2) as pool:
            writer=pool.submit(bound_allow,db,'G01-SYN','SYN-S1',use_code,
                               'reviewer','reviewer-session',**bound_args,fault_hook=pause)
            assert entered.wait(5),'decision did not enter transaction'
            revoker=pool.submit(revoke)
            time.sleep(0.15)
            waiting=not revoker.done()
            release.set()
            assert writer.result(timeout=5)['allowed']
            revoker.result(timeout=5)
        return waiting
    link_credential=approved_credential('link')
    check(race_bound('link',link_credential,lambda:append_grant_event(
        db,'admin','admin-session','reviewer','domain-a','revoke',
        'synthetic-role-revoke','synthetic role revoke',request_id='req-race-role',
        idempotency_key='idem-race-role')),'role_revoke_waits_for_decision_commit')
    check(client.get(path+'link/eligibility').status_code==404,
          'role_revoke_next_read_hidden')
    append_grant_event(db,'admin','admin-session','reviewer','domain-a','grant',
        'synthetic-role-regrant','synthetic role regrant',request_id='req-race-regrant',
        idempotency_key='idem-race-regrant')
    check(client.get(path+'link/eligibility').json()['allowed'],
          'role_regrant_read_current')
    excerpt_credential=approved_credential('excerpt')
    check(race_bound('excerpt',excerpt_credential,lambda:revoke_credential(
        db,'reviewer','reviewer-session',excerpt_credential,'synthetic revoke',
        request_id='req-race-credential',idempotency_key='idem-race-credential')),
        'credential_revoke_waits_for_decision_commit')
    check(not client.get(path+'excerpt/eligibility').json()['allowed'],
          'credential_revoke_next_read_denied')
    revoked_bound_denied=False
    try:
        bound_allow(db,'G01-SYN','SYN-S1','excerpt','reviewer','reviewer-session',
            **{**args,'credential_id':excerpt_credential,
               'request_id':'req-after-credential-revoke',
               'idempotency_key':'idem-after-credential-revoke'})
    except WriteRejected as exc:
        revoked_bound_denied=str(exc)=='credential_unverified'
    check(revoked_bound_denied,'credential_revoke_blocks_subsequent_decision')
    client.cookies.set('pt_session','admin-session')
    client.cookies.set('pt_csrf','csrf')
    grant_path='/api/v1/ops/kb/source-reviewer-grants'
    grant_body={'target_actor_id':'author','domain_code':'domain-a','action':'grant',
                'authority_ref':'synthetic-only','reason':'synthetic HTTP'}
    hostile=client.post(grant_path,json=grant_body,headers={'Origin':'https://attacker.invalid',
        'X-CSRF-Token':'csrf','Idempotency-Key':'pg-http-hostile'})
    check(hostile.status_code==403,'postgres_http_cross_origin_rejected')
    allowed=client.post(grant_path,json=grant_body,headers={'Origin':'http://testserver',
        'X-CSRF-Token':'csrf','Idempotency-Key':'pg-http-grant'})
    check(allowed.status_code==200 and allowed.json()['publishable'] is False,
          'postgres_http_session_csrf_grant')
    with db.connection() as conn:
        check(conn.execute("SELECT COUNT(*) AS n FROM role_grants WHERE actor_id='author' AND role='source_rights_reviewer'").fetchone()['n']==1,
              'postgres_http_grant_projection')
    with db.connection() as conn:
        check(all(conn.execute('SELECT COUNT(*) AS n FROM '+table).fetchone()['n']==0
                  for table in ('concepts','relations','sources')),'public_knowledge_zero')
    print(json.dumps({'status':'ok','checks':len(checks),'labels':checks,
                      'publication_enabled':False},sort_keys=True))


if __name__=='__main__': main()
