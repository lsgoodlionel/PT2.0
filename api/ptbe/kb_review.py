"""Internal package-level review ledger. Never publishes staged records."""
import hashlib
import json

from .domain import has_role, new_id, now, valid_until


class ReviewRejected(ValueError):
    pass


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _actor(conn, actor_id):
    return conn.execute("SELECT actors.id,actors.active,actors.read_level FROM actors "
                        "JOIN accounts ON accounts.actor_id=actors.id WHERE actors.id=?", (actor_id,)).fetchone()


def _session(conn, package_id, *, lock=False):
    row = conn.execute("SELECT r.*,p.digest_sha256 AS current_digest FROM kb_package_review_sessions r "
                       "JOIN kb_staging_packages p ON p.package_id=r.package_id WHERE r.package_id=?"
                       + (" FOR NO KEY UPDATE OF r" if lock else ""), (package_id,)).fetchone()
    if not row:
        raise ReviewRejected("review_session_missing")
    if row["digest_sha256"] != row["current_digest"]:
        raise ReviewRejected("package_digest_changed_reviews_invalid")
    if row["state"] in ("pending_professional", "pending_admin"):
        # Older overlapping transactions could leave the stored phase behind the votes.
        votes = conn.execute("SELECT domain_code,decision FROM kb_package_review_decisions "
                             "WHERE package_id=? AND digest_sha256=? AND stage='professional'",
                             (package_id, row["digest_sha256"])).fetchall()
        if any(vote["decision"] == "reject" for vote in votes):
            return {**dict(row), "state": "rejected"}
        approvals = {vote["domain_code"] for vote in votes if vote["decision"] == "approve"}
        if approvals == set(json.loads(row["domains_json"])):
            return {**dict(row), "state": "pending_admin"}
    return row


def _qualified(conn, actor_id, domain):
    actor = _actor(conn, actor_id)
    if not actor or not actor["active"] or actor["read_level"] < 3 or not has_role(
            conn, actor_id, "professional_reviewer", domain):
        return False
    qualification = conn.execute("SELECT level,expires_at FROM qualifications "
                                 "WHERE actor_id=? AND domain_code=?", (actor_id, domain)).fetchone()
    return bool(qualification and qualification["level"] >= 3 and valid_until(qualification["expires_at"]))


def _decision(conn, package_id, stage, domain):
    return conn.execute("SELECT * FROM kb_package_review_decisions WHERE package_id=? AND stage=? AND domain_code=?",
                        (package_id, stage, domain)).fetchone()


def _audit(conn, actor_id, action, package_id, result):
    conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                 (actor_id, action, package_id, result, now()))


def _expected(actual, expected):
    if expected is not None and actual != expected:
        raise ReviewRejected("package_digest_version_conflict")


def _result(conn, package_id):
    session = _session(conn, package_id)
    decisions = conn.execute("SELECT stage,domain_code,actor_id,decision FROM kb_package_review_decisions "
                             "WHERE package_id=? ORDER BY stage,domain_code", (package_id,)).fetchall()
    return {"package_id": package_id, "digest_sha256": session["digest_sha256"],
            "state": session["state"], "domains": json.loads(session["domains_json"]),
            "decisions": [dict(item) for item in decisions], "publications": 0}


def begin_review(database, package_id, author_id, expected_digest=None):
    with database.transaction() as conn:
        return begin_staged_review(conn, package_id, author_id, expected_digest)


def begin_staged_review(conn, package_id, author_id, expected_digest):
    package = conn.execute("SELECT digest_sha256 FROM kb_staging_packages WHERE package_id=?",
                           (package_id,)).fetchone()
    if not package:
        raise ReviewRejected("staged_package_missing")
    _expected(package["digest_sha256"], expected_digest)
    author = _actor(conn, author_id)
    if not author or not author["active"] or not has_role(conn, author_id, "knowledge_editor", "*"):
        raise ReviewRejected("author_ineligible")
    domains = sorted({domain for row in conn.execute(
        "SELECT payload_json FROM kb_staging_records WHERE package_id=? AND kind IN ('concepts','scope_proposal','edge_proposal')", (package_id,))
        for domain in json.loads(row["payload_json"])["domain_codes"]})
    if not domains:
        raise ReviewRejected("package_domains_missing")
    prior = conn.execute("SELECT * FROM kb_package_review_sessions WHERE package_id=?", (package_id,)).fetchone()
    if prior:
        if (prior["digest_sha256"] != package["digest_sha256"] or prior["author_id"] != author_id or
                json.loads(prior["domains_json"]) != domains):
            raise ReviewRejected("review_session_conflict")
        return _result(conn, package_id)
    conn.execute("INSERT INTO kb_package_review_sessions VALUES (?,?,?,?,?,?)",
                 (package_id, package["digest_sha256"], author_id, _json(domains),
                  "pending_professional", now()))
    _audit(conn, author_id, "kb.review.begin", package_id, "pending_professional")
    return _result(conn, package_id)


def _request_hash(package_id, digest, stage, domain, actor_id, decision, reason, evidence_refs):
    return hashlib.sha256(_json([package_id, digest, stage, domain, actor_id,
                                  decision, reason, evidence_refs]).encode()).hexdigest()


def _check_scope_evidence(conn, package_id, stage, decision, refs):
    if decision != "approve":
        return
    row = conn.execute("SELECT payload_json FROM kb_staging_records WHERE package_id=? AND kind IN ('scope_proposal','edge_proposal')",
                       (package_id,)).fetchone()
    if row:
        draft = json.loads(row["payload_json"])
        checks = draft.get("review_checks", {}).get(stage)
        if checks and not set(checks + draft["locators"]).issubset(refs):
            raise ReviewRejected("decision_payload_invalid")


def professional_decision(database, package_id, domain_code, actor_id, decision, reason, evidence_refs,
                          expected_digest=None):
    if decision not in ("approve", "reject") or not reason.strip() or not evidence_refs:
        raise ReviewRejected("decision_payload_invalid")
    with database.transaction() as conn:
        session = _session(conn, package_id, lock=database.postgres)
        _expected(session["digest_sha256"], expected_digest)
        domains = json.loads(session["domains_json"])
        if domain_code not in domains:
            raise ReviewRejected("domain_not_in_package")
        _check_scope_evidence(conn, package_id, "professional", decision, evidence_refs)
        digest = _request_hash(package_id, session["digest_sha256"], "professional", domain_code,
                               actor_id, decision, reason, evidence_refs)
        prior = _decision(conn, package_id, "professional", domain_code)
        if prior:
            if prior["request_hash"] != digest:
                raise ReviewRejected("decision_conflict")
            return _result(conn, package_id)
        if session["state"] != "pending_professional":
            raise ReviewRejected("review_state_invalid")
        if actor_id == session["author_id"] or not _qualified(conn, actor_id, domain_code):
            raise ReviewRejected("professional_ineligible")
        conn.execute("INSERT INTO kb_package_review_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (new_id(), package_id, session["digest_sha256"], "professional", domain_code,
                      actor_id, decision, reason, _json(evidence_refs), digest, now()))
        if decision == "reject":
            state = "rejected"
        else:
            count = conn.execute("SELECT count(*) AS n FROM kb_package_review_decisions "
                                 "WHERE package_id=? AND stage='professional' AND decision='approve'",
                                 (package_id,)).fetchone()["n"]
            state = "pending_admin" if count == len(domains) else "pending_professional"
        conn.execute("UPDATE kb_package_review_sessions SET state=? WHERE package_id=?", (state, package_id))
        _audit(conn, actor_id, "kb.review.professional", package_id, decision)
        return _result(conn, package_id)


def admin_decision(database, package_id, actor_id, decision, reason, evidence_refs, expected_digest=None):
    if decision not in ("approve", "reject") or not reason.strip() or not evidence_refs:
        raise ReviewRejected("decision_payload_invalid")
    with database.transaction() as conn:
        session = _session(conn, package_id, lock=database.postgres)
        _expected(session["digest_sha256"], expected_digest)
        _check_scope_evidence(conn, package_id, "admin", decision, evidence_refs)
        digest = _request_hash(package_id, session["digest_sha256"], "admin", "*", actor_id,
                               decision, reason, evidence_refs)
        prior = _decision(conn, package_id, "admin", "*")
        if prior:
            if prior["request_hash"] != digest:
                raise ReviewRejected("decision_conflict")
            return _result(conn, package_id)
        if session["state"] != "pending_admin":
            raise ReviewRejected("professional_reviews_incomplete")
        professionals = conn.execute("SELECT domain_code,actor_id,digest_sha256 FROM kb_package_review_decisions "
                                     "WHERE package_id=? AND stage='professional' AND decision='approve'",
                                     (package_id,)).fetchall()
        domains = json.loads(session["domains_json"])
        if len(professionals) != len(domains) or any(
                item["domain_code"] not in domains or item["digest_sha256"] != session["digest_sha256"] or
                not _qualified(conn, item["actor_id"], item["domain_code"]) for item in professionals):
            raise ReviewRejected("professional_reviews_invalid")
        admin = _actor(conn, actor_id)
        if (not admin or not admin["active"] or actor_id == session["author_id"] or
                actor_id in {item["actor_id"] for item in professionals} or
                not has_role(conn, actor_id, "knowledge_admin", "*")):
            raise ReviewRejected("admin_ineligible")
        conn.execute("INSERT INTO kb_package_review_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (new_id(), package_id, session["digest_sha256"], "admin", "*", actor_id,
                      decision, reason, _json(evidence_refs), digest, now()))
        conn.execute("UPDATE kb_package_review_sessions SET state=? WHERE package_id=?",
                     ("approved_internal" if decision == "approve" else "rejected", package_id))
        _audit(conn, actor_id, "kb.review.admin", package_id, decision)
        return _result(conn, package_id)


def review_status(database, package_id):
    with database.connection() as conn:
        return _result(conn, package_id)
