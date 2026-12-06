"""Service-only synthetic G01 write experiment, never registered as HTTP route."""
from datetime import datetime, timezone
import hashlib
import json
from uuid import uuid4

from .domain import has_role, valid_until
from .source_use_decisions import canonical, digest
from .source_use_read import _approved_review
from .package_lock import locked_package


class WriteRejected(ValueError):
    pass


def _stamp():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def _fail(code):
    raise WriteRejected(code)


def _session(conn, actor_id, session_id):
    row = conn.execute('SELECT s.actor_id,s.revoked,s.expires_at,s.auth_epoch,a.auth_epoch AS current_epoch,'
                       'a.active,ac.email_verified_at FROM sessions s JOIN actors a ON a.id=s.actor_id '
                       'JOIN accounts ac ON ac.actor_id=a.id WHERE s.session_hash=?',
                       (hashlib.sha256(session_id.encode()).hexdigest(),)).fetchone()
    if not row or row['actor_id'] != actor_id or row['revoked'] or not row['active'] or not row['email_verified_at'] or row['auth_epoch'] != row['current_epoch'] or not valid_until(row['expires_at']):
        _fail('session_invalid')


def _role_locks(conn, db, domain, actor_ids):
    """After a package lock, serialize current grants with role mutations on PG."""
    if db.postgres:
        for actor_id in sorted(set(actor_ids)):
            conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(?,0))',
                         ('g01-role:' + domain + ':' + actor_id,))


def _package_lock(conn, db, package_id):
    return locked_package(conn, db, package_id)


def _current_grant(conn, actor_id, domain):
    rows = conn.execute("SELECT * FROM kb_source_reviewer_grant_events WHERE actor_id=? AND domain_code=? ORDER BY event_seq", (actor_id, domain)).fetchall()
    event = rows[-1] if rows else None
    if (not event or event['action'] != 'grant' or not event['authority_ref'] or
        datetime.fromisoformat(event['valid_from'].replace('Z', '+00:00')) > datetime.now(timezone.utc) or
        not valid_until(event['valid_until'])):
        return False
    admin = conn.execute('SELECT a.active,ac.email_verified_at FROM actors a JOIN accounts ac ON ac.actor_id=a.id WHERE a.id=?', (event['event_actor_id'],)).fetchone()
    return bool(admin and admin['active'] and admin['email_verified_at'] and event['event_actor_id'] != actor_id and has_role(conn, event['event_actor_id'], 'knowledge_admin', '*'))


def _audit(conn, action, target_kind, target_id, package_id, package_sha, source_sha, use_code, actor_id, domain, outcome, reason, request_sha, request_id, idempotency_key, before=None, after=None):
    if not request_id or not idempotency_key:
        _fail('request_identity_missing')
    conn.execute('INSERT INTO kb_source_write_audit_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                 (str(uuid4()), action, target_kind, target_id, package_id, package_sha, source_sha,
                  use_code, actor_id, domain, outcome, reason, before, after, request_sha,
                  request_id, hashlib.sha256(idempotency_key.encode()).hexdigest(), _stamp()))


def append_grant_event(db, admin_id, session_id, target_id, domain, action, authority_ref, reason,
                       *, request_id, idempotency_key):
    """Append grant history and maintain current role projection in one transaction."""
    if action not in ('grant', 'revoke') or not authority_ref or not reason:
        _fail('invalid')
    with db.transaction() as conn:
        _session(conn, admin_id, session_id)
        if not has_role(conn, admin_id, 'knowledge_admin', '*') or admin_id == target_id:
            _fail('self_grant_or_ineligible')
        target = conn.execute('SELECT a.active,ac.email_verified_at FROM actors a JOIN accounts ac ON ac.actor_id=a.id WHERE a.id=?', (target_id,)).fetchone()
        if not target or not target['active'] or not target['email_verified_at']:
            _fail('target_ineligible')
        _role_locks(conn, db, domain, (target_id,))
        if db.postgres:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('kb_source_reviewer_grant_events_seq',0))")
        request_sha = digest([target_id, domain, action, authority_ref, reason])
        prior = conn.execute("SELECT request_hash,response_json FROM idempotency WHERE actor_id=? AND action='kb.source_role.event' AND key=?", (admin_id, idempotency_key)).fetchone()
        if prior:
            if prior['request_hash'] != request_sha:
                _fail('idempotency_conflict')
            return json.loads(prior['response_json'])['event_seq']
        seq = conn.execute('SELECT COALESCE(MAX(event_seq),0)+1 AS n FROM kb_source_reviewer_grant_events').fetchone()['n']
        conn.execute('INSERT INTO kb_source_reviewer_grant_events VALUES (?,?,?,?,?,?,?,?,?)',
                     (seq, target_id, domain, 'source_rights_reviewer', action, authority_ref, admin_id, _stamp(), None))
        if action == 'grant':
            conn.execute('INSERT INTO role_grants(actor_id,role,domain_code,expires_at) VALUES (?,?,?,NULL) '
                         'ON CONFLICT(actor_id,role,domain_code) DO UPDATE SET expires_at=NULL',
                         (target_id, 'source_rights_reviewer', domain))
        else:
            conn.execute("DELETE FROM role_grants WHERE actor_id=? AND role='source_rights_reviewer' AND domain_code=?",
                         (target_id, domain))
        _audit(conn, 'reviewer.' + action, 'reviewer', target_id, None, None, None, None,
               admin_id, domain, action, reason, request_sha, request_id, idempotency_key)
        conn.execute('INSERT INTO idempotency(actor_id,action,key,request_hash,response_json) VALUES (?,?,?,?,?)',
                     (admin_id, 'kb.source_role.event', idempotency_key, request_sha,
                      canonical({'event_seq':seq})))
        return seq


def revoke_credential(db, actor_id, session_id, credential_id, reason, *, request_id, idempotency_key,
                      fault_hook=None):
    """Append immutable revocation audit and update 014's compatibility projection."""
    if not reason:
        _fail('invalid')
    with db.transaction() as conn:
        _session(conn, actor_id, session_id)
        locator = conn.execute('SELECT v.package_id FROM kb_source_rights_credentials c '
                               'JOIN kb_source_version_records v ON v.id=c.version_id WHERE c.id=?',
                               (credential_id,)).fetchone()
        if not locator or not _package_lock(conn, db, locator['package_id']):
            _fail('missing_or_revoked')
        _session(conn, actor_id, session_id)
        query = 'SELECT c.*,v.package_id,v.package_digest_sha256,v.source_code FROM kb_source_rights_credentials c JOIN kb_source_version_records v ON v.id=c.version_id WHERE c.id=?'
        preview = conn.execute(query, (credential_id,)).fetchone()
        if not preview or preview['package_id'] != locator['package_id']:
            _fail('missing_or_revoked')
        domain = _domain(conn, preview['package_id'], preview['source_code'])
        _role_locks(conn, db, domain, (actor_id,))
        _session(conn, actor_id, session_id)
        if db.postgres:
            query += ' FOR UPDATE OF c'
        row = conn.execute(query, (credential_id,)).fetchone()
        if not row:
            _fail('missing_or_revoked')
        request_sha = digest([credential_id, reason])
        prior = conn.execute("SELECT request_hash,response_json FROM idempotency WHERE actor_id=? AND action='kb.source_credential.revoke' AND key=?", (actor_id,idempotency_key)).fetchone()
        if prior:
            if prior['request_hash'] != request_sha:
                _fail('idempotency_conflict')
            return json.loads(prior['response_json'])['revoked_at']
        if row['revoked_at']:
            _fail('missing_or_revoked')
        if row['package_id'] != preview['package_id'] or row['source_code'] != preview['source_code']:
            _fail('missing_or_revoked')
        if not has_role(conn, actor_id, 'source_rights_reviewer', domain) or not _current_grant(conn, actor_id, domain):
            _fail('reviewer_ineligible')
        stamp = _stamp()
        conn.execute('UPDATE kb_source_rights_credentials SET revoked_at=? WHERE id=? AND revoked_at IS NULL', (stamp, credential_id))
        _audit(conn, 'credential.revoke', 'credential', credential_id, row['package_id'], row['package_digest_sha256'], row['source_record_sha256'], row['use_code'], actor_id, domain, 'revoke', reason, request_sha, request_id, idempotency_key, before=row['evidence_sha256'], after=digest([row['evidence_sha256'], stamp]))
        conn.execute('INSERT INTO idempotency(actor_id,action,key,request_hash,response_json) VALUES (?,?,?,?,?)',
                     (actor_id,'kb.source_credential.revoke',idempotency_key,request_sha,canonical({'revoked_at':stamp})))
        if fault_hook:
            fault_hook()
        return stamp


def _domain(conn, package_id, source_code):
    rows = conn.execute("SELECT payload_json FROM kb_staging_records WHERE package_id=? AND kind='concepts'", (package_id,)).fetchall()
    domains = {d for row in rows for item in [json.loads(row['payload_json'])]
               if source_code in item.get('evidence_source_codes', item.get('source_codes', []))
               for d in item.get('domain_codes', [])}
    if len(domains) != 1:
        _fail('domain_ambiguous')
    return next(iter(domains))


def record_review(db, package_id, source_code, kind, outcome, fact, actor_id, session_id,
                  *, expected_digest, expected_source_sha, conflict_declaration, reason,
                  request_id, idempotency_key):
    """Synthetic controlled version/credential outcome; no real permission claim."""
    if (kind not in ('version','credential') or outcome not in ('approve','reject','needs_material') or
        conflict_declaration not in ('no_conflict','conflict') or not reason or not idempotency_key):
        _fail('invalid')
    if outcome == 'approve' and conflict_declaration != 'no_conflict':
        _fail('conflict_declared')
    request_sha = digest([package_id,source_code,kind,outcome,fact,expected_digest,
                          expected_source_sha,conflict_declaration,reason])
    with db.transaction() as conn:
        _session(conn, actor_id, session_id)
        package = _package_lock(conn, db, package_id)
        source_row = conn.execute("SELECT payload_json FROM kb_staging_records WHERE package_id=? AND kind='sources' AND code=?", (package_id,source_code)).fetchone()
        if not package or not source_row:
            _fail('hidden')
        _session(conn, actor_id, session_id)
        source = json.loads(source_row['payload_json'])
        review = conn.execute('SELECT author_id,digest_sha256 FROM kb_package_review_sessions WHERE package_id=?', (package_id,)).fetchone()
        domain = _domain(conn,package_id,source_code)
        checker_ids = [actor_id]
        if kind == 'credential' and outcome == 'approve':
            prior_version = conn.execute('SELECT verified_by_actor_id FROM kb_source_version_records '
                                         'WHERE id=?', (fact.get('version_id'),)).fetchone()
            if prior_version:
                checker_ids.append(prior_version['verified_by_actor_id'])
        _role_locks(conn, db, domain, checker_ids)
        _session(conn, actor_id, session_id)
        if not review or actor_id == review['author_id'] or not has_role(conn,actor_id,'source_rights_reviewer',domain) or not _current_grant(conn,actor_id,domain):
            _fail('reviewer_ineligible')
        if package['digest_sha256'] != expected_digest or review['digest_sha256'] != expected_digest or digest(source) != expected_source_sha:
            _fail('snapshot_conflict')
        manifest = json.loads(package['manifest_json'])
        base_id,base_sha,base_version = (manifest.get('base_package_id'),manifest.get('base_digest_sha256'),manifest.get('base_package_version'))
        base = conn.execute('SELECT digest_sha256,manifest_json FROM kb_staging_packages WHERE package_id=?', (base_id,)).fetchone() if base_id else None
        if not all((base_id,base_sha,base_version)) or not base or base['digest_sha256'] != base_sha or json.loads(base['manifest_json']).get('package_version') != base_version:
            _fail('baseline_conflict')
        action = 'kb.source_review.'+kind
        prior = conn.execute('SELECT request_hash,response_json FROM idempotency WHERE actor_id=? AND action=? AND key=?', (actor_id,action,idempotency_key)).fetchone()
        if prior:
            if prior['request_hash'] != request_sha:
                _fail('idempotency_conflict')
            return json.loads(prior['response_json'])
        target_id = str(uuid4()) if outcome == 'approve' else None
        supersedes_target_id = fact.get('supersedes_target_id') if outcome != 'approve' else None
        stamped = _stamp()
        use_code = fact.get('use_code') if kind == 'credential' else None
        previous_fact = None
        if outcome != 'approve':
            table = 'kb_source_version_records' if kind == 'version' else 'kb_source_rights_credentials'
            if supersedes_target_id:
                query = 'SELECT * FROM '+table+' WHERE id=?'
                if db.postgres:
                    query += ' FOR UPDATE'
                previous_fact = conn.execute(query,(supersedes_target_id,)).fetchone()
                if not previous_fact or previous_fact['revoked_at']:
                    _fail('prior_fact_missing')
                prior_version = (previous_fact if kind == 'version' else conn.execute(
                    'SELECT * FROM kb_source_version_records WHERE id=?',
                    (previous_fact['version_id'],)).fetchone())
                if (not prior_version or prior_version['package_id'] != package_id or
                    prior_version['package_digest_sha256'] != expected_digest or
                    prior_version['source_code'] != source_code or
                    prior_version['source_record_sha256'] != expected_source_sha or
                    (kind == 'credential' and use_code != previous_fact['use_code'])):
                    _fail('prior_fact_conflict')
                approved = conn.execute("SELECT payload_sha256 FROM kb_source_review_events WHERE subject_kind=? AND target_id=? AND outcome='approve'",
                                        (kind,supersedes_target_id)).fetchone()
                if not approved or approved['payload_sha256'] != digest(dict(previous_fact)):
                    _fail('prior_review_missing')
                conn.execute('UPDATE '+table+' SET revoked_at=? WHERE id=? AND revoked_at IS NULL',
                             (stamped,supersedes_target_id))
            else:
                if kind == 'version':
                    live = conn.execute('SELECT 1 FROM kb_source_version_records WHERE package_id=? AND package_digest_sha256=? AND source_code=? AND source_record_sha256=? AND revoked_at IS NULL LIMIT 1',
                                        (package_id,expected_digest,source_code,expected_source_sha)).fetchone()
                else:
                    live = conn.execute('SELECT 1 FROM kb_source_rights_credentials c JOIN kb_source_version_records v ON v.id=c.version_id WHERE v.package_id=? AND v.package_digest_sha256=? AND v.source_code=? AND c.source_record_sha256=? AND c.use_code=? AND c.revoked_at IS NULL LIMIT 1',
                                        (package_id,expected_digest,source_code,expected_source_sha,use_code)).fetchone()
                if live:
                    _fail('prior_target_required')
        if outcome == 'approve' and kind == 'version':
            if (fact.get('source_version_ref') != source.get('source_version_ref') or
                fact.get('version_locator') != source.get('version_locator') or
                not all(isinstance(fact.get(key),str) and len(fact[key])==64 for key in ('content_sha256','version_proof_sha256'))):
                _fail('version_fact_invalid')
            existing = conn.execute('SELECT 1 FROM kb_source_version_records WHERE package_id=? '
                                    'AND package_digest_sha256=? AND source_code=? '
                                    'AND source_record_sha256=? AND revoked_at IS NULL LIMIT 1',
                                    (package_id,expected_digest,source_code,expected_source_sha)).fetchone()
            if existing:
                _fail('prior_target_required')
            conn.execute('INSERT INTO kb_source_version_records VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                         (target_id,package_id,expected_digest,source_code,expected_source_sha,
                          fact['source_version_ref'],fact['version_locator'],fact['content_sha256'],
                          fact['version_proof_sha256'],actor_id,stamped,None))
        if outcome == 'approve' and kind == 'credential':
            version = conn.execute('SELECT * FROM kb_source_version_records WHERE id=?', (fact.get('version_id'),)).fetchone()
            if (not version or version['package_id'] != package_id or version['package_digest_sha256'] != expected_digest or
                version['source_code'] != source_code or version['source_record_sha256'] != expected_source_sha or version['revoked_at'] or
                fact.get('material_scope') != source.get('material_scope') or fact.get('territory') != source.get('territory') or
                fact.get('channel') != ('download' if use_code == 'export' else 'public-site') or
                use_code not in ('link','excerpt','adaptation','public_display','export') or
                not all(isinstance(fact.get(key),str) and len(fact[key])==64 for key in ('evidence_sha256','document_sha256')) or
                not fact.get('rights_holder') or not fact.get('document_locator') or
                not valid_until(fact.get('valid_until'))):
                _fail('credential_fact_invalid')
            if (version['verified_by_actor_id'] == review['author_id'] or
                not has_role(conn, version['verified_by_actor_id'], 'source_rights_reviewer', domain) or
                not _current_grant(conn, version['verified_by_actor_id'], domain) or
                not _approved_review(conn, 'version', version, review['author_id'], package_id,
                                     expected_digest, source_code, expected_source_sha)):
                _fail('review_event_missing')
            existing = conn.execute('SELECT 1 FROM kb_source_rights_credentials WHERE version_id=? '
                                    'AND source_record_sha256=? AND use_code=? AND revoked_at IS NULL LIMIT 1',
                                    (version['id'],expected_source_sha,use_code)).fetchone()
            if existing:
                _fail('prior_target_required')
            conn.execute('INSERT INTO kb_source_rights_credentials VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                         (target_id,version['id'],expected_source_sha,use_code,fact['material_scope'],
                          fact['channel'],fact['territory'],fact['evidence_sha256'],fact['rights_holder'],
                          fact['document_locator'],fact['document_sha256'],actor_id,stamped,
                          fact.get('valid_from') or stamped,fact.get('valid_until'),None))
        stored_fact = (conn.execute('SELECT * FROM '+('kb_source_version_records' if kind=='version' else 'kb_source_rights_credentials')+' WHERE id=?', (target_id,)).fetchone() if target_id else None)
        payload_sha = digest(dict(stored_fact)) if stored_fact else digest(fact)
        event_id = str(uuid4())
        conn.execute('INSERT INTO kb_source_review_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                     (event_id,kind,target_id,supersedes_target_id,outcome,package_id,expected_digest,source_code,
                      expected_source_sha,use_code,actor_id,conflict_declaration,reason,payload_sha,stamped))
        _audit(conn,action,kind,target_id or event_id,package_id,expected_digest,expected_source_sha,
               use_code,actor_id,domain,outcome,reason,request_sha,request_id,idempotency_key,
               before=digest(dict(previous_fact)) if previous_fact else None,
               after=payload_sha)
        response={'event_id':event_id,'target_id':target_id,
                  'supersedes_target_id':supersedes_target_id,'outcome':outcome,'publishable':False}
        conn.execute('INSERT INTO idempotency(actor_id,action,key,request_hash,response_json) VALUES (?,?,?,?,?)',
                     (actor_id,action,idempotency_key,request_sha,canonical(response)))
        return response


def bound_allow(db, package_id, source_code, use_code, actor_id, session_id, *,
                expected_digest, expected_base_id, expected_base_digest, expected_base_version,
                expected_source_sha, version_id, credential_id, expected_tip_id,
                conflict_declaration, reason, idempotency_key, request_id, fault_hook=None):
    """One 012 decision + 014 binding/attestation + audit/idempotency transaction."""
    if not idempotency_key or not reason or conflict_declaration != 'no_conflict':
        _fail('invalid')
    request_sha = digest([package_id, source_code, use_code, expected_digest, expected_base_id,
                          expected_base_digest, expected_base_version, expected_source_sha,
                          version_id, credential_id, expected_tip_id, conflict_declaration, reason])
    with db.transaction() as conn:
        _session(conn, actor_id, session_id)
        package = _package_lock(conn, db, package_id)
        source_row = conn.execute("SELECT payload_json FROM kb_staging_records WHERE package_id=? AND kind='sources' AND code=?", (package_id, source_code)).fetchone()
        if not package or not source_row:
            _fail('hidden')
        _session(conn, actor_id, session_id)
        domain = _domain(conn, package_id, source_code)
        review = conn.execute('SELECT author_id,digest_sha256 FROM kb_package_review_sessions WHERE package_id=?', (package_id,)).fetchone()
        manifest = json.loads(package['manifest_json'])
        base = conn.execute('SELECT digest_sha256,manifest_json FROM kb_staging_packages WHERE package_id=?', (expected_base_id,)).fetchone()
        if (not review or package['digest_sha256'] != expected_digest or review['digest_sha256'] != expected_digest or
            manifest.get('digest_sha256') != expected_digest or
            (manifest.get('base_package_id'), manifest.get('base_digest_sha256'), manifest.get('base_package_version')) != (expected_base_id, expected_base_digest, expected_base_version) or
            not base or base['digest_sha256'] != expected_base_digest or json.loads(base['manifest_json']).get('package_version') != expected_base_version):
            _fail('baseline_conflict')
        source = json.loads(source_row['payload_json'])
        if digest(source) != expected_source_sha or not source.get('source_version_ref') or not source.get('version_locator'):
            _fail('source_conflict')
        version = conn.execute('SELECT * FROM kb_source_version_records WHERE id=?', (version_id,)).fetchone()
        credential = conn.execute('SELECT * FROM kb_source_rights_credentials WHERE id=?', (credential_id,)).fetchone()
        if version and credential:
            _role_locks(conn, db, domain, (actor_id, version['verified_by_actor_id'],
                                           credential['checked_by_actor_id']))
        else:
            _role_locks(conn, db, domain, (actor_id,))
        _session(conn, actor_id, session_id)
        if not review or actor_id == review['author_id'] or not has_role(conn, actor_id, 'source_rights_reviewer', domain) or not _current_grant(conn, actor_id, domain):
            _fail('reviewer_ineligible')
        if (not version or not credential or version['package_id'] != package_id or version['package_digest_sha256'] != expected_digest or
            version['source_code'] != source_code or version['source_record_sha256'] != expected_source_sha or
            version['source_version_ref'] != source['source_version_ref'] or version['version_locator'] != source['version_locator'] or version['revoked_at'] or
            credential['version_id'] != version_id or credential['source_record_sha256'] != expected_source_sha or credential['use_code'] != use_code or credential['revoked_at'] or
            credential['material_scope'] != source.get('material_scope') or credential['territory'] != source.get('territory') or credential['channel'] != ('download' if use_code == 'export' else 'public-site') or
            datetime.fromisoformat(credential['valid_from'].replace('Z', '+00:00')) > datetime.now(timezone.utc) or
            not valid_until(credential['valid_until']) or version['verified_by_actor_id'] == review['author_id'] or credential['checked_by_actor_id'] == review['author_id']):
            _fail('credential_unverified')
        for checker in (version['verified_by_actor_id'], credential['checked_by_actor_id']):
            if not has_role(conn, checker, 'source_rights_reviewer', domain) or not _current_grant(conn, checker, domain):
                _fail('checker_ineligible')
        for kind, fact in (('version', version), ('credential', credential)):
            if not _approved_review(conn, kind, fact, review['author_id'], package_id,
                                    expected_digest, source_code, expected_source_sha,
                                    use_code if kind == 'credential' else None):
                _fail('review_event_missing')
        old = conn.execute("SELECT request_hash,response_json FROM idempotency WHERE actor_id=? AND action='kb.source_use.bound_allow' AND key=?", (actor_id, idempotency_key)).fetchone()
        if old:
            if old['request_hash'] != request_sha:
                _fail('idempotency_conflict')
            return json.loads(old['response_json'])
        rows = conn.execute('SELECT id,supersedes_decision_id FROM kb_source_use_decisions WHERE package_id=? AND package_digest_sha256=? AND source_code=? AND source_record_sha256=? AND use_code=?', (package_id, expected_digest, source_code, expected_source_sha, use_code)).fetchall()
        tips = [row['id'] for row in rows if row['id'] not in {r['supersedes_decision_id'] for r in rows if r['supersedes_decision_id']}]
        if len(tips) > 1 or (tips[0] if tips else None) != expected_tip_id:
            _fail('decision_conflict')
        if tips:
            _fail('legacy_or_existing_chain_requires_separate_compatibility_card')
        decision_id, stamp = str(uuid4()), _stamp()
        conn.execute('INSERT INTO kb_source_use_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                     (decision_id, package_id, expected_digest, source_code, expected_source_sha,
                      source['source_version_ref'], use_code, 'allow', actor_id, '[]', reason,
                      stamp, credential['valid_until'], stamp, None))
        conn.execute('INSERT INTO kb_source_decision_credentials VALUES (?,?,?)',
                     (decision_id, credential_id, credential['evidence_sha256']))
        conn.execute('INSERT INTO kb_source_decision_attestations VALUES (?,?,?,?)',
                     (decision_id, actor_id, conflict_declaration, stamp))
        _audit(conn, 'source_use.bound_allow', 'decision', decision_id, package_id, expected_digest,
               expected_source_sha, use_code, actor_id, domain, 'allow', reason, request_sha,
               request_id, idempotency_key,
               after=digest([decision_id, credential_id, credential['evidence_sha256']]))
        conn.execute('INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)',
                     (actor_id, 'kb.source_use.bound_allow', decision_id, 'allow', stamp))
        response = {'decision_id': decision_id, 'allowed': True, 'publishable': False}
        conn.execute('INSERT INTO idempotency(actor_id,action,key,request_hash,response_json) VALUES (?,?,?,?,?)',
                     (actor_id, 'kb.source_use.bound_allow', idempotency_key, request_sha, canonical(response)))
        if fault_hook:
            fault_hook()
        return response
