"""Named source-use decisions for staged packages; never publishes records."""
import hashlib
import json

from .domain import has_role, new_id, now, valid_until
from .kb_preview import assess_source_license
from .package_lock import locked_package


class SourceUseRejected(ValueError):
    pass


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def decide(database, package_id, actor_id, session_hash, payload, idempotency_key):
    """Serialize by staged package and append a CAS decision plus audit atomically."""
    action = "kb.source_use.decide"
    request_hash = digest([package_id, payload])
    with database.transaction() as conn:
        package = locked_package(conn, database, package_id)
        if not package:
            raise SourceUseRejected("hidden")
        review = conn.execute("SELECT * FROM kb_package_review_sessions WHERE package_id=?",
                              (package_id,)).fetchone()
        if not review:
            raise SourceUseRejected("review_session_missing")
        domains = json.loads(review["domains_json"])
        visible = (has_role(conn, actor_id, "knowledge_admin", "*") or
                   has_role(conn, actor_id, "knowledge_editor", "*") or
                   review["author_id"] == actor_id or
                   any(has_role(conn, actor_id, "source_rights_reviewer", d) for d in domains))
        if not visible:
            raise SourceUseRejected("hidden")
        session = conn.execute("SELECT s.actor_id,s.auth_epoch,s.expires_at,s.revoked,"
                               "a.active,a.auth_epoch AS current_epoch,ac.email_verified_at "
                               "FROM sessions s JOIN actors a ON a.id=s.actor_id "
                               "JOIN accounts ac ON ac.actor_id=a.id WHERE s.session_hash=?",
                               (session_hash,)).fetchone()
        if (not session or session["actor_id"] != actor_id or session["revoked"] or
                not session["active"] or not session["email_verified_at"] or
                session["auth_epoch"] != session["current_epoch"] or
                not valid_until(session["expires_at"])):
            raise SourceUseRejected("session_invalid")
        source_row = conn.execute("SELECT payload_json FROM kb_staging_records WHERE package_id=? "
                                  "AND kind='sources' AND code=?", (package_id, payload["source_code"])).fetchone()
        if not source_row:
            raise SourceUseRejected("source_missing")
        source = json.loads(source_row["payload_json"])
        source_hash = digest(source)
        manifest = json.loads(package["manifest_json"])
        base_id = manifest.get("base_package_id")
        base_digest = manifest.get("base_digest_sha256")
        base_version = manifest.get("base_package_version")
        if (package["digest_sha256"] != payload["expected_digest"] or
                review["digest_sha256"] != package["digest_sha256"] or
                manifest.get("digest_sha256") != package["digest_sha256"] or
                (base_id, base_digest, base_version) !=
                (payload["expected_base_package_id"], payload["expected_base_digest_sha256"],
                 payload["expected_base_package_version"]) or
                not all((base_id, base_digest, base_version))):
            raise SourceUseRejected("package_version_conflict")
        base = conn.execute("SELECT digest_sha256,manifest_json FROM kb_staging_packages WHERE package_id=?",
                            (base_id,)).fetchone()
        if (not base or base["digest_sha256"] != base_digest or
                json.loads(base["manifest_json"]).get("package_version") != base_version):
            raise SourceUseRejected("baseline_conflict")
        if (source_hash != payload["expected_source_record_sha256"] or
                source.get("identifier") != payload["source_version_ref"]):
            raise SourceUseRejected("source_version_conflict")
        if payload["decision"] == "allow" and assess_source_license(source)["status"] == "unresolved":
            raise SourceUseRejected("source_license_unresolved")
        affected = {domain for row in conn.execute(
            "SELECT payload_json FROM kb_staging_records WHERE package_id=? AND kind='concepts'",
            (package_id,)) for concept in [json.loads(row["payload_json"])]
            if payload["source_code"] in concept.get("evidence_source_codes", concept.get("source_codes", []))
            for domain in concept.get("domain_codes", [])}
        if len(affected) != 1 or not affected.issubset(set(domains)):
            raise SourceUseRejected("source_domain_ambiguous")
        domain = next(iter(affected))
        if (actor_id == review["author_id"] or
                not has_role(conn, actor_id, "source_rights_reviewer", domain)):
            raise SourceUseRejected("reviewer_ineligible")
        evidence = payload["authority_evidence_refs"]
        if (not payload["reason"].strip() or not payload["source_version_ref"].strip() or
                not evidence or any(not ref["authority_ref"].strip() or
                                    not ref["locator"].strip() or
                                    ref["source_locator"] != source.get("locator") or
                                    ref["use_code"] != payload["use_code"] or
                                ref["source_version_ref"] != payload["source_version_ref"]
                                for ref in evidence)):
            raise SourceUseRejected("evidence_invalid")
        if payload["valid_until"] is not None and not valid_until(payload["valid_until"]):
            raise SourceUseRejected("valid_until_invalid")
        prior_key = conn.execute("SELECT request_hash,response_json FROM idempotency "
                                 "WHERE actor_id=? AND action=? AND key=?",
                                 (actor_id, action, idempotency_key)).fetchone()
        if prior_key:
            if prior_key["request_hash"] != request_hash:
                raise SourceUseRejected("idempotency_conflict")
            return json.loads(prior_key["response_json"])
        rows = conn.execute("SELECT id,supersedes_decision_id FROM kb_source_use_decisions "
                            "WHERE package_id=? AND package_digest_sha256=? AND source_code=? "
                            "AND source_record_sha256=? AND use_code=?",
                            (package_id, package["digest_sha256"], payload["source_code"],
                             source_hash, payload["use_code"])).fetchall()
        current = [row["id"] for row in rows if row["id"] not in
                   {item["supersedes_decision_id"] for item in rows if item["supersedes_decision_id"]}]
        if len(current) > 1 or (current[0] if current else None) != payload["expected_current_decision_id"]:
            raise SourceUseRejected("decision_predecessor_conflict")
        decision_id, timestamp = new_id(), now()
        conn.execute("INSERT INTO kb_source_use_decisions "
                     "(id,package_id,package_digest_sha256,source_code,source_record_sha256,"
                     "source_version_ref,use_code,decision,actor_id,authority_evidence_refs_json,"
                     "reason,valid_from,valid_until,decided_at,supersedes_decision_id) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (decision_id, package_id, package["digest_sha256"], payload["source_code"],
                      source_hash, payload["source_version_ref"], payload["use_code"],
                      payload["decision"], actor_id, canonical(evidence), payload["reason"],
                      timestamp, payload["valid_until"], timestamp, current[0] if current else None))
        response = {"decision_id": decision_id, "package_id": package_id,
                    "package_digest_sha256": package["digest_sha256"],
                    "source_code": payload["source_code"], "source_record_sha256": source_hash,
                    "use_code": payload["use_code"], "decision": payload["decision"],
                    "supersedes_decision_id": current[0] if current else None,
                    "publishable": False}
        conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                     (actor_id, action, decision_id, payload["decision"], timestamp))
        conn.execute("INSERT INTO idempotency(actor_id,action,key,request_hash,response_json) "
                     "VALUES (?,?,?,?,?)", (actor_id, action, idempotency_key,
                                          request_hash, canonical(response)))
        return response
