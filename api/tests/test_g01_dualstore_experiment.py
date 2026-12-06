"""Synthetic SQLite experiment for unnumbered G01 review write invariants."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from fastapi.testclient import TestClient

from ptbe.app import create_app
from ptbe.db import Database
from ptbe.g01_dualstore_experiment import WriteRejected, append_grant_event, bound_allow, revoke_credential, record_review
from ptbe.source_use_decisions import canonical, digest
from ptbe.source_use_decisions import decide as legacy_decide, SourceUseRejected
import hashlib


START = '2026-12-01T00:00:00Z'


class G01WriteExperimentTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='pt2_g01_synthetic_')
        self.addCleanup(self.temp.cleanup)
        self.db_path = str(Path(self.temp.name) / 'test.sqlite3')
        self.db = Database(self.db_path)
        # Numbered 016 is installed by Database on this isolated descendant.
        self.source = {'code':'SYN-S1','identifier':'work-id','locator':'archive://synthetic',
                       'source_version_ref':'work-v1','version_locator':'archive://synthetic-v1',
                       'material_scope':'pages-1-2','territory':'CN','license':'declared',
                       'use_conditions':'public-site'}
        self.source_sha = digest(self.source)
        with self.db.transaction() as conn:
            for actor_id in ('author','reviewer','admin'):
                conn.execute('INSERT INTO actors(id) VALUES (?)', (actor_id,))
                conn.execute('INSERT INTO accounts VALUES (?,?,?,?,?)',
                             (actor_id, actor_id+'@example.invalid','unused',START,START))
            conn.execute('INSERT INTO role_grants VALUES (?,?,?,?)', ('admin','knowledge_admin','*',None))
            conn.execute('INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)',
                         ('SYN-BASE','b'*64,canonical({'package_version':'v0.3','digest_sha256':'b'*64}),
                          'candidate_unreviewed',START))
            conn.execute('INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)',
                         ('G01-SYN','a'*64,canonical({'package_version':'v0.4','digest_sha256':'a'*64,
                                                   'base_package_id':'SYN-BASE','base_digest_sha256':'b'*64,
                                                   'base_package_version':'v0.3'}),'candidate_unreviewed',START))
            conn.execute('INSERT INTO kb_staging_records VALUES (?,?,?,?,?)',
                         ('G01-SYN','sources',0,'SYN-S1',canonical(self.source)))
            conn.execute('INSERT INTO kb_staging_records VALUES (?,?,?,?,?)',
                         ('G01-SYN','concepts',0,'SYN-C1',canonical({'code':'SYN-C1',
                                                                    'domain_codes':['domain-a'],
                                                                    'source_codes':['SYN-S1']})))
            conn.execute('INSERT INTO kb_package_review_sessions VALUES (?,?,?,?,?,?)',
                         ('G01-SYN','a'*64,'author','["domain-a"]','pending_professional',START))
        self.db.add_session('admin','admin-session','csrf','2099-01-01T00:00:00Z')
        self.db.add_session('reviewer','reviewer-session','csrf','2099-01-01T00:00:00Z')
        append_grant_event(self.db,'admin','admin-session','reviewer','domain-a','grant','synthetic-authority','synthetic grant',request_id='req-grant',idempotency_key='idem-grant')
        with self.db.transaction() as conn:
            conn.execute('INSERT INTO kb_source_version_records VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                         ('SYN-V1','G01-SYN','a'*64,'SYN-S1',self.source_sha,'work-v1',
                          'archive://synthetic-v1','c'*64,'d'*64,'reviewer',START,None))
            conn.execute('INSERT INTO kb_source_rights_credentials VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                         ('SYN-E1','SYN-V1',self.source_sha,'public_display','pages-1-2',
                          'public-site','CN','e'*64,'synthetic-holder','archive://synthetic-rights',
                          'f'*64,'reviewer',START,START,None,None))
            for kind,target in (('version','SYN-V1'),('credential','SYN-E1')):
                table = 'kb_source_version_records' if kind=='version' else 'kb_source_rights_credentials'
                fact = conn.execute('SELECT * FROM '+table+' WHERE id=?', (target,)).fetchone()
                conn.execute('INSERT INTO kb_source_review_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                             (kind+'-approval',kind,target,None,'approve','G01-SYN','a'*64,'SYN-S1',
                              self.source_sha,'public_display' if kind=='credential' else None,
                              'reviewer','no_conflict','synthetic only',digest(dict(fact)),START))
        with patch.dict(os.environ, {'PTBE_SOURCE_READ_CANDIDATE':'1',
                                     'PTBE_G01_READWRITE_CANDIDATE':'1',
                                     'PTBE_G01_WRITE_CANDIDATE':'1', 'APP_ENV':'test'}):
            self.client = TestClient(create_app(self.db_path))
        self.addCleanup(self.client.close)

    def kwargs(self):
        return dict(expected_digest='a'*64,expected_base_id='SYN-BASE',expected_base_digest='b'*64,
                    expected_base_version='v0.3',expected_source_sha=self.source_sha,
                    version_id='SYN-V1',credential_id='SYN-E1',expected_tip_id=None,
                    conflict_declaration='no_conflict',reason='synthetic review',idempotency_key='key-1',request_id='req-decision')

    def legacy_payload(self):
        return {'expected_digest':'a'*64,'expected_base_package_id':'SYN-BASE',
                'expected_base_digest_sha256':'b'*64,'expected_base_package_version':'v0.3',
                'source_code':'SYN-S1','expected_source_record_sha256':self.source_sha,
                'source_version_ref':'work-id','use_code':'public_display','decision':'deny',
                'authority_evidence_refs':[{'authority_ref':'synthetic-only',
                    'locator':'archive://synthetic-rights','source_locator':'archive://synthetic',
                    'use_code':'public_display','source_version_ref':'work-id'}],
                'reason':'synthetic legacy deny','expected_current_decision_id':None,
                'valid_until':None}

    def test_legacy_first_new_root_rejected_and_old_row_unbound(self):
        payload=self.legacy_payload()
        old=legacy_decide(self.db,'G01-SYN','reviewer',
                          hashlib.sha256(b'reviewer-session').hexdigest(),payload,'legacy-key')
        self.assertEqual(legacy_decide(self.db,'G01-SYN','reviewer',
            hashlib.sha256(b'reviewer-session').hexdigest(),payload,'legacy-key'),old)
        before=self.counts()
        with self.assertRaisesRegex(WriteRejected,'legacy_or_existing_chain'):
            self.decide(expected_tip_id=old['decision_id'])
        self.assertEqual(self.counts(),before)
        self.assertFalse(self.read()['allowed'])

    def test_new_root_first_legacy_empty_tip_cas_rejected(self):
        self.decide()
        before=self.counts()
        with self.assertRaisesRegex(SourceUseRejected,'decision_predecessor_conflict'):
            legacy_decide(self.db,'G01-SYN','reviewer',
                          hashlib.sha256(b'reviewer-session').hexdigest(),
                          self.legacy_payload(),'legacy-after-key')
        self.assertEqual(self.counts(),before)
        self.assertTrue(self.read()['allowed'])

    def decide(self, **overrides):
        args=self.kwargs();args.update(overrides)
        return bound_allow(self.db,'G01-SYN','SYN-S1','public_display','reviewer','reviewer-session',**args)

    def counts(self):
        with self.db.connection() as conn:
            return {table:conn.execute('SELECT COUNT(*) AS n FROM '+table).fetchone()['n'] for table in (
                'kb_source_use_decisions','kb_source_decision_credentials','kb_source_decision_attestations',
                'kb_source_write_audit_events','idempotency','audit','concepts','relations','sources')}

    def read(self):
        self.client.cookies.set('pt_session','reviewer-session')
        return self.client.get('/api/v1/ops/kb/packages/G01-SYN/sources/SYN-S1/uses/public_display/eligibility').json()

    def http_post(self, path, payload, key='http-key', session='reviewer-session',
                  origin='http://testserver', csrf='csrf'):
        self.client.cookies.set('pt_session',session)
        self.client.cookies.set('pt_csrf',csrf)
        return self.client.post(path,json=payload,headers={'Origin':origin,
                                'X-CSRF-Token':csrf,'Idempotency-Key':key})

    def test_http_candidate_off_and_production_guard(self):
        path='/api/v1/ops/kb/source-reviewer-grants'
        with patch.dict(os.environ, {'PTBE_G01_WRITE_CANDIDATE':'0'}):
            off=TestClient(create_app(self.db_path))
        self.assertEqual(off.post(path,json={}).status_code,404)
        off.close()
        with patch.dict(os.environ, {'PTBE_G01_WRITE_CANDIDATE':'1',
                                     'PTBE_SOURCE_READ_CANDIDATE':'1',
                                     'PTBE_G01_READWRITE_CANDIDATE':'1',
                                     'APP_ENV':'production'}):
            prod=TestClient(create_app(self.db_path))
        self.assertEqual(prod.post(path,json={}).status_code,404)
        prod.close()

    def test_http_requires_current_cookie_origin_csrf_and_ignores_bearer(self):
        path='/api/v1/ops/kb/packages/G01-SYN/sources/SYN-S1/uses/public_display/bound-decisions'
        payload={key:value for key,value in self.kwargs().items()
                 if key not in ('request_id','idempotency_key')}
        self.assertEqual(self.client.post(path,json=payload,headers={'Authorization':'Bearer synthetic'}).status_code,401)
        self.assertEqual(self.http_post(path,payload,origin='https://attacker.invalid').status_code,403)
        self.assertEqual(self.http_post(path,payload,csrf='wrong').status_code,403)
        self.assertEqual(self.http_post(path,{**payload,'verified':True}).status_code,422)
        self.assertEqual(self.http_post(path,payload,key='').status_code,422)
        with self.db.transaction() as conn:
            conn.execute("UPDATE sessions SET revoked=1 WHERE actor_id='reviewer'")
        self.assertEqual(self.http_post(path,payload).status_code,401)
        self.assertEqual(self.counts()['kb_source_use_decisions'],0)

    def test_http_bound_decision_idempotency_and_current_role(self):
        path='/api/v1/ops/kb/packages/G01-SYN/sources/SYN-S1/uses/public_display/bound-decisions'
        payload={key:value for key,value in self.kwargs().items()
                 if key not in ('request_id','idempotency_key')}
        first=self.http_post(path,payload,key='http-decision')
        self.assertEqual(first.status_code,200,first.text)
        self.assertTrue(first.json()['allowed'])
        same=self.http_post(path,payload,key='http-decision')
        self.assertEqual(same.json(),first.json())
        changed=self.http_post(path,{**payload,'reason':'changed'},key='http-decision')
        self.assertEqual((changed.status_code,changed.json()['error']['code']),(409,'IDEMPOTENCY_KEY_REUSED'))
        self.assertEqual(self.counts()['kb_source_use_decisions'],1)
        grant_path='/api/v1/ops/kb/source-reviewer-grants'
        revoked=self.http_post(grant_path,{'target_actor_id':'reviewer','domain_code':'domain-a',
            'action':'revoke','authority_ref':'synthetic','reason':'synthetic revoke'},
            key='http-grant-revoke',session='admin-session')
        self.assertEqual(revoked.status_code,200,revoked.text)
        self.client.cookies.set('pt_session','reviewer-session')
        hidden=self.client.get('/api/v1/ops/kb/packages/G01-SYN/sources/SYN-S1/uses/public_display/eligibility')
        self.assertEqual(hidden.status_code,404)
        denied=self.http_post(path,payload,key='http-after-role-revoke')
        self.assertEqual(denied.status_code,404)

    def test_http_review_author_is_hidden_and_negative_rechecks(self):
        path='/api/v1/ops/kb/packages/G01-SYN/sources/SYN-S1/reviews'
        body={'kind':'credential','outcome':'needs_material',
              'fact':{'supersedes_target_id':'SYN-E1','use_code':'public_display'},
              'expected_digest':'a'*64,'expected_source_sha':self.source_sha,
              'conflict_declaration':'no_conflict','reason':'synthetic missing'}
        self.db.add_session('author','author-session','csrf','2099-01-01T00:00:00Z')
        append_grant_event(self.db,'admin','admin-session','author','domain-a','grant',
                           'synthetic-authority','synthetic author role',request_id='req-author-role',
                           idempotency_key='idem-author-role')
        denied=self.http_post(path,body,key='author-review',session='author-session')
        self.assertEqual(denied.status_code,404)
        self.decide()
        result=self.http_post(path,body,key='review-negative')
        self.assertEqual(result.status_code,200,result.text)
        self.assertFalse(self.read()['allowed'])
        with self.db.connection() as conn:
            audit=conn.execute("SELECT request_id FROM kb_source_write_audit_events WHERE action='kb.source_review.credential' AND outcome='needs_material'").fetchone()
            self.assertTrue(audit and audit['request_id'])

    def test_http_review_decision_and_revoke_complete_synthetic_chain(self):
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM kb_source_rights_credentials WHERE id='SYN-E1'")
            conn.execute("DELETE FROM kb_source_version_records WHERE id='SYN-V1'")
        review_path='/api/v1/ops/kb/packages/G01-SYN/sources/SYN-S1/reviews'
        common={'expected_digest':'a'*64,'expected_source_sha':self.source_sha,
                'conflict_declaration':'no_conflict','reason':'synthetic HTTP review'}
        version=self.http_post(review_path,{**common,'kind':'version','outcome':'approve',
            'fact':{'source_version_ref':'work-v1','version_locator':'archive://synthetic-v1',
                    'content_sha256':'c'*64,'version_proof_sha256':'d'*64}},key='http-version')
        self.assertEqual(version.status_code,200,version.text)
        credential=self.http_post(review_path,{**common,'kind':'credential','outcome':'approve',
            'fact':{'version_id':version.json()['target_id'],'use_code':'public_display',
                    'material_scope':'pages-1-2','channel':'public-site','territory':'CN',
                    'evidence_sha256':'e'*64,'rights_holder':'synthetic-holder',
                    'document_locator':'archive://synthetic-rights','document_sha256':'f'*64,
                    'valid_from':START}},key='http-credential')
        self.assertEqual(credential.status_code,200,credential.text)
        args=self.kwargs()
        args.update(version_id=version.json()['target_id'],credential_id=credential.json()['target_id'])
        decision_path='/api/v1/ops/kb/packages/G01-SYN/sources/SYN-S1/uses/public_display/bound-decisions'
        decision=self.http_post(decision_path,{k:v for k,v in args.items()
                 if k not in ('request_id','idempotency_key')},key='http-bound')
        self.assertEqual(decision.status_code,200,decision.text)
        self.assertTrue(self.read()['allowed'])
        revoked=self.http_post('/api/v1/ops/kb/source-credentials/'+credential.json()['target_id']+'/revoke',
                               {'reason':'synthetic HTTP revoke'},key='http-revoke')
        self.assertEqual(revoked.status_code,200,revoked.text)
        self.assertFalse(self.read()['allowed'])
        for table in ('concepts','relations','sources'):
            self.assertEqual(self.counts()[table],0)

    def _new_link_credential(self):
        result=record_review(self.db,'G01-SYN','SYN-S1','credential','approve',
            {'version_id':'SYN-V1','use_code':'link','material_scope':'pages-1-2',
             'channel':'public-site','territory':'CN','evidence_sha256':'1'*64,
             'rights_holder':'synthetic-holder','document_locator':'archive://synthetic-link',
             'document_sha256':'2'*64,'valid_from':START},
            'reviewer','reviewer-session',expected_digest='a'*64,
            expected_source_sha=self.source_sha,conflict_declaration='no_conflict',
            reason='synthetic link',request_id='req-link',idempotency_key='idem-link')
        return result['target_id']

    def _race_bound(self, credential_id, revoke):
        entered, release=Event(), Event()
        args=self.kwargs()
        args.update(credential_id=credential_id,request_id='req-race-bound',
                    idempotency_key='idem-race-bound')
        def pause():
            entered.set()
            if not release.wait(5):
                raise RuntimeError('race release timeout')
        with ThreadPoolExecutor(max_workers=2) as pool:
            writer=pool.submit(bound_allow,self.db,'G01-SYN','SYN-S1','link',
                               'reviewer','reviewer-session',**args,fault_hook=pause)
            self.assertTrue(entered.wait(5))
            revoker=pool.submit(revoke)
            time.sleep(0.1)
            waiting=not revoker.done()
            release.set()
            self.assertTrue(writer.result(timeout=5)['allowed'])
            revoker.result(timeout=5)
        self.assertTrue(waiting)
        with self.db.connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM kb_source_use_decisions WHERE use_code='link'").fetchone()['n'],1)
            self.assertEqual(conn.execute('SELECT COUNT(*) AS n FROM concepts').fetchone()['n'],0)

    def test_sqlite_credential_revoke_waits_for_bound_commit_and_next_read_denies(self):
        credential_id=self._new_link_credential()
        self._race_bound(credential_id, lambda:revoke_credential(
            self.db,'reviewer','reviewer-session',credential_id,'synthetic revoke',
            request_id='req-race-revoke',idempotency_key='idem-race-revoke'))
        self.client.cookies.set('pt_session','reviewer-session')
        response=self.client.get('/api/v1/ops/kb/packages/G01-SYN/sources/SYN-S1/uses/link/eligibility')
        self.assertEqual(response.status_code,200)
        self.assertFalse(response.json()['allowed'])

    def test_sqlite_credential_revoke_first_blocks_new_bound_decision(self):
        credential_id=self._new_link_credential()
        revoke_credential(self.db,'reviewer','reviewer-session',credential_id,
                          'synthetic prior revoke',request_id='req-first-revoke',
                          idempotency_key='idem-first-revoke')
        args=self.kwargs()
        args.update(credential_id=credential_id,request_id='req-after-revoke',
                    idempotency_key='idem-after-revoke')
        before=self.counts()
        with self.assertRaisesRegex(WriteRejected,'credential_unverified'):
            bound_allow(self.db,'G01-SYN','SYN-S1','link','reviewer','reviewer-session',**args)
        self.assertEqual(self.counts(),before)

    def test_sqlite_role_revoke_waits_for_bound_commit_and_next_read_hides(self):
        credential_id=self._new_link_credential()
        self._race_bound(credential_id, lambda:append_grant_event(
            self.db,'admin','admin-session','reviewer','domain-a','revoke',
            'synthetic-revoke','synthetic role revoke',request_id='req-race-role',
            idempotency_key='idem-race-role'))
        self.client.cookies.set('pt_session','reviewer-session')
        response=self.client.get('/api/v1/ops/kb/packages/G01-SYN/sources/SYN-S1/uses/link/eligibility')
        self.assertEqual(response.status_code,404)

    def test_bound_allow_atomic_and_read_display_only(self):
        before=self.counts()
        result=self.decide()
        after=self.counts()
        self.assertEqual(result['publishable'],False)
        for name in ('kb_source_use_decisions','kb_source_decision_credentials',
                     'kb_source_decision_attestations','kb_source_write_audit_events','idempotency','audit'):
            self.assertEqual(after[name],before[name]+1,name)
        for name in ('concepts','relations','sources'):
            self.assertEqual(after[name],0)
        with self.db.connection() as conn:
            audit=conn.execute("SELECT request_id,idempotency_key_digest FROM kb_source_write_audit_events WHERE action='source_use.bound_allow'").fetchone()
            self.assertEqual(audit['request_id'],'req-decision')
            self.assertEqual(len(audit['idempotency_key_digest']),64)
        self.assertTrue(self.read()['allowed'])
        export=self.client.get('/api/v1/ops/kb/packages/G01-SYN/sources/SYN-S1/uses/export/eligibility').json()
        self.assertFalse(export['allowed'])

    def test_fault_rolls_back_all_six_writes(self):
        before=self.counts()
        def fail(): raise RuntimeError('synthetic fault')
        with self.assertRaises(RuntimeError): self.decide(fault_hook=fail)
        self.assertEqual(self.counts(),before)
        self.assertFalse(self.read()['allowed'])

    def test_idempotent_replay_and_changed_key_conflict(self):
        first=self.decide(); before=self.counts()
        self.assertEqual(self.decide(),first)
        self.assertEqual(self.counts(),before)
        with self.assertRaisesRegex(WriteRejected,'idempotency_conflict'):
            self.decide(reason='changed synthetic reason')
        self.assertEqual(self.counts(),before)

    def test_stale_base_and_conflict_declaration_no_delta(self):
        before=self.counts()
        with self.assertRaisesRegex(WriteRejected,'baseline_conflict'):
            self.decide(expected_base_digest='0'*64)
        with self.assertRaisesRegex(WriteRejected,'invalid'):
            self.decide(conflict_declaration='conflict')
        self.assertEqual(self.counts(),before)

    def test_checker_author_and_admin_self_grant_rejected(self):
        before=self.counts()
        with self.assertRaisesRegex(WriteRejected,'self_grant_or_ineligible'):
            append_grant_event(self.db,'admin','admin-session','admin','domain-a','grant','self','self',request_id='req-self',idempotency_key='idem-self')
        with self.db.transaction() as conn:
            conn.execute("UPDATE kb_source_version_records SET verified_by_actor_id='author' WHERE id='SYN-V1'")
        with self.assertRaisesRegex(WriteRejected,'credential_unverified'):
            self.decide()
        after=self.counts()
        self.assertEqual(after['kb_source_use_decisions'],before['kb_source_use_decisions'])
        self.assertEqual(after['kb_source_write_audit_events'],before['kb_source_write_audit_events'])

    def test_revocation_history_immutable_and_next_read_denied(self):
        self.decide()
        before=self.read();self.assertTrue(before['allowed'])
        revoke_credential(self.db,'reviewer','reviewer-session','SYN-E1','synthetic revoke',request_id='req-revoke',idempotency_key='idem-revoke')
        self.assertFalse(self.read()['allowed'])
        with self.db.transaction() as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE kb_source_write_audit_events SET reason='changed' WHERE action='credential.revoke'")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM kb_source_review_events WHERE id='version-approval'")

    def test_grant_revoke_event_is_append_only_and_denies_next_read(self):
        self.decide()
        self.assertTrue(self.read()['allowed'])
        seq = append_grant_event(self.db,'admin','admin-session','reviewer','domain-a',
                                 'revoke','synthetic-revoke','synthetic role revoke',request_id='req-grant-revoke',idempotency_key='idem-grant-revoke')
        self.assertEqual(seq,2)
        with self.db.connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM role_grants WHERE actor_id='reviewer' AND role='source_rights_reviewer'").fetchone()['n'],0)
        response=self.client.get('/api/v1/ops/kb/packages/G01-SYN/sources/SYN-S1/uses/public_display/eligibility')
        self.assertEqual((response.status_code,response.json()['error']['code']),(404,'RESOURCE_NOT_FOUND'))
        with self.db.transaction() as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM kb_source_reviewer_grant_events WHERE event_seq=2")

    def test_grant_and_role_projection_roll_back_together(self):
        with self.db.connection() as conn:
            before=conn.execute('SELECT COUNT(*) AS n FROM kb_source_reviewer_grant_events').fetchone()['n']
        with self.assertRaisesRegex(WriteRejected,'request_identity_missing'):
            append_grant_event(self.db,'admin','admin-session','author','domain-a',
                               'grant','synthetic-authority','synthetic grant',
                               request_id='',idempotency_key='idem-bad-grant')
        with self.db.connection() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) AS n FROM kb_source_reviewer_grant_events').fetchone()['n'],before)
            self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM role_grants WHERE actor_id='author'").fetchone()['n'],0)

    def test_review_event_must_match_current_fact_digest(self):
        with self.db.transaction() as conn:
            conn.execute("UPDATE kb_source_rights_credentials SET document_sha256=? WHERE id='SYN-E1'", ('9'*64,))
        before=self.counts()
        with self.assertRaisesRegex(WriteRejected,'review_event_missing'):
            self.decide()
        self.assertEqual(self.counts(),before)

    def test_controlled_version_and_credential_approval(self):
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM kb_source_rights_credentials WHERE id='SYN-E1'")
            conn.execute("DELETE FROM kb_source_version_records WHERE id='SYN-V1'")
        common=dict(expected_digest='a'*64,expected_source_sha=self.source_sha,
                    conflict_declaration='no_conflict',reason='synthetic review',
                    request_id='req-version',idempotency_key='idem-version')
        version=record_review(self.db,'G01-SYN','SYN-S1','version','approve',
                              {'source_version_ref':'work-v1','version_locator':'archive://synthetic-v1',
                               'content_sha256':'c'*64,'version_proof_sha256':'d'*64},
                              'reviewer','reviewer-session',**common)
        credential=record_review(self.db,'G01-SYN','SYN-S1','credential','approve',
                                 {'version_id':version['target_id'],'use_code':'public_display',
                                  'material_scope':'pages-1-2','channel':'public-site','territory':'CN',
                                  'evidence_sha256':'e'*64,'rights_holder':'synthetic-holder',
                                  'document_locator':'archive://synthetic-rights','document_sha256':'f'*64,
                                  'valid_from':START},
                                 'reviewer','reviewer-session',
                                 expected_digest='a'*64,expected_source_sha=self.source_sha,
                                 conflict_declaration='no_conflict',reason='synthetic review',
                                 request_id='req-credential',idempotency_key='idem-credential')
        args=self.kwargs();args.update(version_id=version['target_id'],credential_id=credential['target_id'])
        result=bound_allow(self.db,'G01-SYN','SYN-S1','public_display','reviewer',
                           'reviewer-session',**args)
        self.assertTrue(result['allowed'])
        self.assertTrue(self.read()['allowed'])

    def test_controlled_reject_and_needs_material_have_no_usable_fact(self):
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM kb_source_rights_credentials WHERE id='SYN-E1'")
            conn.execute("DELETE FROM kb_source_version_records WHERE id='SYN-V1'")
        before=self.counts()
        for outcome in ('reject','needs_material'):
            result=record_review(self.db,'G01-SYN','SYN-S1','version',outcome,
                                 {'source_version_ref':'work-v1','reason':'synthetic missing'},
                                 'reviewer','reviewer-session',expected_digest='a'*64,
                                 expected_source_sha=self.source_sha,
                                 conflict_declaration='no_conflict',reason='synthetic '+outcome,
                                 request_id='req-'+outcome,idempotency_key='idem-'+outcome)
            self.assertIsNone(result['target_id'])
        with self.db.connection() as conn:
            rows=conn.execute("SELECT outcome,target_id FROM kb_source_review_events WHERE outcome IN ('reject','needs_material')").fetchall()
            self.assertEqual({row['outcome'] for row in rows},{'reject','needs_material'})
            self.assertTrue(all(row['target_id'] is None for row in rows))
            self.assertEqual(conn.execute('SELECT COUNT(*) AS n FROM kb_source_version_records').fetchone()['n'],0)
        self.assertEqual(self.counts()['kb_source_use_decisions'],before['kb_source_use_decisions'])

    def test_legacy_012_free_text_unbound_and_cannot_be_upgraded(self):
        with self.db.transaction() as conn:
            conn.execute('INSERT INTO kb_source_use_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                         ('legacy','G01-SYN','a'*64,'SYN-S1',self.source_sha,'work-v1',
                          'public_display','allow','reviewer','[{"authority_ref":"free-text"}]',
                          'legacy',START,None,START,None))
        self.assertFalse(self.read()['allowed'])
        before=self.counts()
        with self.assertRaisesRegex(WriteRejected,'legacy_or_existing_chain'):
            self.decide(expected_tip_id='legacy')
        self.assertEqual(self.counts(),before)

    def test_legacy_chain_preserved_new_package_version_has_fresh_bound_root(self):
        with self.db.transaction() as conn:
            conn.execute('INSERT INTO kb_source_use_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                         ('legacy','G01-SYN','a'*64,'SYN-S1',self.source_sha,'work-v1',
                          'public_display','allow','reviewer','[{"authority_ref":"free-text"}]',
                          'legacy',START,None,START,None))
            legacy_before=dict(conn.execute("SELECT * FROM kb_source_use_decisions WHERE id='legacy'").fetchone())
            conn.execute('INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)',
                         ('G01-SYN-NEXT','2'*64,canonical({'package_version':'v0.5','digest_sha256':'2'*64,
                                                          'base_package_id':'G01-SYN','base_digest_sha256':'a'*64,
                                                          'base_package_version':'v0.4'}),
                          'candidate_unreviewed',START))
            conn.execute('INSERT INTO kb_staging_records VALUES (?,?,?,?,?)',
                         ('G01-SYN-NEXT','sources',0,'SYN-S1',canonical(self.source)))
            conn.execute('INSERT INTO kb_staging_records VALUES (?,?,?,?,?)',
                         ('G01-SYN-NEXT','concepts',0,'SYN-C1',canonical({'code':'SYN-C1',
                                                                       'domain_codes':['domain-a'],
                                                                       'source_codes':['SYN-S1']})))
            conn.execute('INSERT INTO kb_package_review_sessions VALUES (?,?,?,?,?,?)',
                         ('G01-SYN-NEXT','2'*64,'author','["domain-a"]','pending_professional',START))
        old_path='/api/v1/ops/kb/packages/G01-SYN/sources/SYN-S1/uses/public_display/eligibility'
        self.client.cookies.set('pt_session','reviewer-session')
        self.assertFalse(self.client.get(old_path).json()['allowed'])
        version=record_review(self.db,'G01-SYN-NEXT','SYN-S1','version','approve',
                              {'source_version_ref':'work-v1','version_locator':'archive://synthetic-v1',
                               'content_sha256':'c'*64,'version_proof_sha256':'d'*64},
                              'reviewer','reviewer-session',expected_digest='2'*64,
                              expected_source_sha=self.source_sha,conflict_declaration='no_conflict',
                              reason='synthetic successor',request_id='req-next-version',
                              idempotency_key='idem-next-version')
        credential=record_review(self.db,'G01-SYN-NEXT','SYN-S1','credential','approve',
                                 {'version_id':version['target_id'],'use_code':'public_display',
                                  'material_scope':'pages-1-2','channel':'public-site','territory':'CN',
                                  'evidence_sha256':'e'*64,'rights_holder':'synthetic-holder',
                                  'document_locator':'archive://synthetic-rights','document_sha256':'f'*64,
                                  'valid_from':START},
                                 'reviewer','reviewer-session',expected_digest='2'*64,
                                 expected_source_sha=self.source_sha,conflict_declaration='no_conflict',
                                 reason='synthetic successor',request_id='req-next-credential',
                                 idempotency_key='idem-next-credential')
        bound_allow(self.db,'G01-SYN-NEXT','SYN-S1','public_display','reviewer',
                    'reviewer-session',expected_digest='2'*64,expected_base_id='G01-SYN',
                    expected_base_digest='a'*64,expected_base_version='v0.4',
                    expected_source_sha=self.source_sha,version_id=version['target_id'],
                    credential_id=credential['target_id'],expected_tip_id=None,
                    conflict_declaration='no_conflict',reason='synthetic successor',
                    idempotency_key='idem-next-decision',request_id='req-next-decision')
        next_path=old_path.replace('/G01-SYN/','/G01-SYN-NEXT/')
        self.assertTrue(self.client.get(next_path).json()['allowed'])
        self.assertFalse(self.client.get(old_path).json()['allowed'])
        with self.db.connection() as conn:
            self.assertEqual(dict(conn.execute("SELECT * FROM kb_source_use_decisions WHERE id='legacy'").fetchone()),legacy_before)
            self.assertEqual(conn.execute('SELECT COUNT(*) AS n FROM concepts').fetchone()['n'],0)

    def test_read_rejects_author_as_checker_even_with_matching_review_event(self):
        append_grant_event(self.db,'admin','admin-session','author','domain-a','grant',
                           'synthetic-authority','synthetic author role',request_id='req-author-grant',
                           idempotency_key='idem-author-grant')
        self.decide()
        self.assertTrue(self.read()['allowed'])
        with self.db.transaction() as conn:
            conn.execute("UPDATE kb_source_version_records SET verified_by_actor_id='author' WHERE id='SYN-V1'")
            fact=conn.execute("SELECT * FROM kb_source_version_records WHERE id='SYN-V1'").fetchone()
            # Synthetic corrupt-store negative: production append-only trigger prevents this rewrite.
            conn.execute('DROP TRIGGER kb_source_review_events_no_update')
            conn.execute("UPDATE kb_source_review_events SET actor_id='author',payload_sha256=? WHERE id='version-approval'",
                         (digest(dict(fact)),))
        self.assertFalse(self.read()['allowed'])

    def test_read_rejects_latest_admin_self_grant(self):
        self.decide()
        self.assertTrue(self.read()['allowed'])
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO role_grants VALUES (?,?,?,?)", ('reviewer','knowledge_admin','*',None))
            conn.execute("INSERT INTO kb_source_reviewer_grant_events VALUES (?,?,?,?,?,?,?,?,?)",
                         (2,'reviewer','domain-a','source_rights_reviewer','grant',
                          'synthetic-self','reviewer',START,None))
        self.assertFalse(self.read()['allowed'])

    def test_read_rejects_missing_review_event_for_current_fact(self):
        self.decide()
        self.assertTrue(self.read()['allowed'])
        with self.db.transaction() as conn:
            # Synthetic corrupt-store negative only; production append-only trigger blocks this.
            conn.execute('DROP TRIGGER kb_source_review_events_no_delete')
            conn.execute("DELETE FROM kb_source_review_events WHERE id='version-approval'")
        self.assertFalse(self.read()['allowed'])

    def _assert_negative_review(self, outcome, kind, target, use_code=None):
        self.decide()
        self.assertTrue(self.read()['allowed'])
        result=record_review(self.db,'G01-SYN','SYN-S1',kind,outcome,
                             {'supersedes_target_id':target, **({'use_code':use_code} if use_code else {})},
                             'reviewer','reviewer-session',expected_digest='a'*64,
                             expected_source_sha=self.source_sha,conflict_declaration='no_conflict',
                             reason='synthetic '+outcome,request_id='req-negative-'+outcome,
                             idempotency_key='idem-negative-'+outcome)
        self.assertEqual(result['supersedes_target_id'],target)
        self.assertFalse(self.read()['allowed'])
        table='kb_source_version_records' if kind=='version' else 'kb_source_rights_credentials'
        with self.db.connection() as conn:
            fact=conn.execute('SELECT revoked_at FROM '+table+' WHERE id=?',(target,)).fetchone()
            event=conn.execute('SELECT supersedes_target_id FROM kb_source_review_events WHERE id=?',
                               (result['event_id'],)).fetchone()
            audit=conn.execute('SELECT before_sha256,after_sha256 FROM kb_source_write_audit_events WHERE request_id=?',
                               ('req-negative-'+outcome,)).fetchone()
            self.assertTrue(fact['revoked_at'])
            self.assertEqual(event['supersedes_target_id'],target)
            self.assertTrue(audit['before_sha256'] and audit['after_sha256'])

    def test_reject_credential_revokes_projection_and_next_read(self):
        self._assert_negative_review('reject','credential','SYN-E1','public_display')

    def test_needs_material_version_revokes_projection_and_next_read(self):
        self._assert_negative_review('needs_material','version','SYN-V1')

    def test_negative_review_failed_audit_rolls_back_projection_and_event(self):
        self.decide()
        before=self.counts()
        with self.assertRaisesRegex(WriteRejected,'request_identity_missing'):
            record_review(self.db,'G01-SYN','SYN-S1','credential','needs_material',
                          {'supersedes_target_id':'SYN-E1','use_code':'public_display'},
                          'reviewer','reviewer-session',expected_digest='a'*64,
                          expected_source_sha=self.source_sha,conflict_declaration='no_conflict',
                          reason='synthetic missing',request_id='',idempotency_key='idem-failed-negative')
        self.assertEqual(self.counts(),before)
        self.assertTrue(self.read()['allowed'])
        with self.db.connection() as conn:
            self.assertIsNone(conn.execute("SELECT revoked_at FROM kb_source_rights_credentials WHERE id='SYN-E1'").fetchone()['revoked_at'])

    def test_read_and_write_both_reject_orphan_negative_event(self):
        # Corrupt-store negative: the service writes event and projection atomically.
        with self.db.transaction() as conn:
            conn.execute('INSERT INTO kb_source_review_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                         ('orphan-negative','credential',None,'SYN-E1','reject','G01-SYN',
                          'a'*64,'SYN-S1',self.source_sha,'public_display','reviewer',
                          'no_conflict','synthetic orphan',digest({'synthetic':'orphan'}),START))
        self.assertFalse(self.read()['allowed'])
        before=self.counts()
        with self.assertRaisesRegex(WriteRejected,'review_event_missing'):
            self.decide()
        self.assertEqual(self.counts(),before)


if __name__=='__main__': unittest.main()
