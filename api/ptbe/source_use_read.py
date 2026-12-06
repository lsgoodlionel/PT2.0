"""Internal, read-only source-use preflight; no publication or export effect."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json

from .domain import has_role, valid_until
from .source_use_decisions import digest
from .source_use_evaluator import Decision, Evidence, Result, Reviewer, Snapshot, Subject, Version, evaluate


class SourceUseReadHidden(ValueError):
    pass


def _utc(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timezone required")
    return parsed.astimezone(timezone.utc)


def _sha(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _one(items):
    return items[0] if len(items) == 1 else None


def _role_event(conn, actor_id, domain, at):
    rows = conn.execute("SELECT * FROM kb_source_reviewer_grant_events WHERE actor_id=? "
                        "AND domain_code=? AND role='source_rights_reviewer' ORDER BY event_seq",
                        (actor_id, domain)).fetchall()
    current = [row for row in rows if _utc(row["valid_from"]) <= at]
    return current[-1] if current else None


def _account_active(conn, actor_id):
    row = conn.execute("SELECT a.active,ac.email_verified_at FROM actors a "
                       "JOIN accounts ac ON ac.actor_id=a.id WHERE a.id=?", (actor_id,)).fetchone()
    return bool(row and row["active"] and row["email_verified_at"])


def _grant_valid(conn, event, at, strict=False):
    return bool(event and event["action"] == "grant" and event["authority_ref"] and
                event["event_actor_id"] and
                (not strict or event["event_actor_id"] != event["actor_id"]) and
                _account_active(conn, event["event_actor_id"]) and
                has_role(conn, event["event_actor_id"], "knowledge_admin", "*") and
                (not event["valid_until"] or _utc(event["valid_until"]) > at))


def _approved_review(conn, kind, row, author_id, package_id, package_digest,
                     source_code, source_sha, use_code=None):
    checker = row["verified_by_actor_id"] if kind == "version" else row["checked_by_actor_id"]
    if checker == author_id:
        return False
    events = conn.execute("SELECT * FROM kb_source_review_events WHERE subject_kind=? AND target_id=? AND outcome='approve'",
                          (kind, row["id"])).fetchall()
    if len(events) != 1:
        return False
    event = events[0]
    if (event["actor_id"] != checker or event["conflict_declaration"] != "no_conflict" or
        event["package_id"] != package_id or event["package_digest_sha256"] != package_digest or
        event["source_code"] != source_code or event["source_record_sha256"] != source_sha or
        event["use_code"] != use_code or event["payload_sha256"] != digest(dict(row))):
        return False
    negative = conn.execute("SELECT 1 FROM kb_source_review_events WHERE subject_kind=? AND "
                            "supersedes_target_id=? AND outcome IN ('reject','needs_material') LIMIT 1",
                            (kind, row["id"])).fetchone()
    return negative is None


def _reader(conn, package_id, source_code, use_code, actor_id, session_id, at, strict_review=False):
    session_hash = hashlib.sha256(session_id.encode()).hexdigest()
    session = conn.execute("SELECT s.actor_id,s.revoked,s.expires_at,s.auth_epoch AS session_epoch,"
                           "a.auth_epoch AS current_epoch,a.active,ac.email_verified_at "
                           "FROM sessions s JOIN actors a ON a.id=s.actor_id "
                           "JOIN accounts ac ON ac.actor_id=a.id WHERE s.session_hash=?",
                           (session_hash,)).fetchone()
    if (not session or session["actor_id"] != actor_id or session["revoked"] or
            not session["active"] or not session["email_verified_at"] or
            session["session_epoch"] != session["current_epoch"] or
            not valid_until(session["expires_at"])):
        raise SourceUseReadHidden("hidden")
    package = conn.execute("SELECT * FROM kb_staging_packages WHERE package_id=?",
                           (package_id,)).fetchone()
    source_row = conn.execute("SELECT payload_json FROM kb_staging_records WHERE package_id=? "
                              "AND kind='sources' AND code=?", (package_id, source_code)).fetchone()
    if not package or not source_row:
        raise SourceUseReadHidden("hidden")
    source = json.loads(source_row["payload_json"])
    source_sha = digest(source)
    affected = {domain for row in conn.execute(
        "SELECT payload_json FROM kb_staging_records WHERE package_id=? AND kind='concepts'",
        (package_id,)) for concept in [json.loads(row["payload_json"])]
        if source_code in concept.get("evidence_source_codes", concept.get("source_codes", []))
        for domain in concept.get("domain_codes", [])}
    if len(affected) != 1:
        raise SourceUseReadHidden("hidden")
    domain = next(iter(affected))
    if not (has_role(conn, actor_id, "knowledge_admin", "*") or
            has_role(conn, actor_id, "source_rights_reviewer", domain)):
        raise SourceUseReadHidden("hidden")
    manifest = json.loads(package["manifest_json"])
    review = conn.execute("SELECT author_id,digest_sha256 FROM kb_package_review_sessions "
                          "WHERE package_id=?", (package_id,)).fetchone()
    base_id = manifest.get("base_package_id")
    base_digest = manifest.get("base_digest_sha256")
    base_version = manifest.get("base_package_version")
    base = conn.execute("SELECT digest_sha256,manifest_json FROM kb_staging_packages WHERE package_id=?",
                        (base_id,)).fetchone() if base_id else None
    baseline_verified = bool(
        base_id and base_digest and base_version and base and
        base["digest_sha256"] == base_digest and
        json.loads(base["manifest_json"]).get("package_version") == base_version and
        manifest.get("digest_sha256") == package["digest_sha256"] and
        review and review["digest_sha256"] == package["digest_sha256"])
    version_ref = source.get("source_version_ref") or ""
    locator = source.get("version_locator") or ""
    material = source.get("material_scope") or ""
    territory = source.get("territory") or ""
    channel = "download" if use_code == "export" else "public-site"
    subject = Subject(package_id, package["digest_sha256"], base_id or "",
                      base_digest or "", base_version or "", source_code,
                      source_sha, version_ref, locator, domain,
                      review["author_id"] if review else "",
                      use_code, material, channel, territory)
    if not all((version_ref, locator, material, territory)):
        return Result(False, "source_version_unverified")
    rows = conn.execute("SELECT * FROM kb_source_version_records WHERE package_id=? "
                        "AND package_digest_sha256=? AND source_code=?",
                        (package_id, package["digest_sha256"], source_code)).fetchall()
    exact = [row for row in rows if row["source_record_sha256"] == source_sha and
             row["source_version_ref"] == version_ref and row["version_locator"] == locator]
    version_row = _one(exact)
    version = None
    if version_row:
        verifier_event = _role_event(conn, version_row["verified_by_actor_id"], domain, at)
        version = Version(version_row["id"], package_id, package["digest_sha256"],
                          source_code, source_sha, version_ref, locator,
                          bool(_sha(version_row["content_sha256"]) and
                               _sha(version_row["version_proof_sha256"]) and
                               (not strict_review or _approved_review(
                                   conn, "version", version_row, review["author_id"] if review else "",
                                   package_id, package["digest_sha256"], source_code, source_sha)) and
                               version_row["checked_at"] and
                               _account_active(conn, version_row["verified_by_actor_id"]) and
                               has_role(conn, version_row["verified_by_actor_id"],
                                        "source_rights_reviewer", domain) and
                               _grant_valid(conn, verifier_event, at, strict_review)),
                          bool(version_row["revoked_at"] and _utc(version_row["revoked_at"]) <= at))
    decision_rows = conn.execute("SELECT * FROM kb_source_use_decisions WHERE package_id=? "
                                 "AND package_digest_sha256=? AND source_code=? AND use_code=?",
                                 (package_id, package["digest_sha256"], source_code, use_code)).fetchall()
    links = {}
    for row in decision_rows:
        links[row["id"]] = conn.execute("SELECT credential_id,evidence_sha256 FROM "
                                        "kb_source_decision_credentials WHERE decision_id=?",
                                        (row["id"],)).fetchall()
    decisions = tuple(Decision(row["id"], row["package_id"],
                               row["package_digest_sha256"], row["source_code"],
                               row["source_record_sha256"], row["source_version_ref"],
                               row["use_code"], row["decision"], row["actor_id"],
                               row["supersedes_decision_id"],
                               tuple(item["credential_id"] for item in links[row["id"]]),
                               row["valid_from"], row["valid_until"]) for row in decision_rows)
    evidence = []
    for credential_id in {item["credential_id"] for group in links.values() for item in group}:
        row = conn.execute("SELECT * FROM kb_source_rights_credentials WHERE id=?",
                           (credential_id,)).fetchone()
        if not row:
            continue
        bound = all(item["evidence_sha256"] == row["evidence_sha256"]
                    for group in links.values() for item in group
                    if item["credential_id"] == credential_id)
        checker = _role_event(conn, row["checked_by_actor_id"], domain, at)
        verified = bool(bound and _sha(row["evidence_sha256"]) and
                        _sha(row["document_sha256"]) and row["rights_holder"] and
                        (not strict_review or _approved_review(
                            conn, "credential", row, review["author_id"] if review else "",
                            package_id, package["digest_sha256"], source_code, source_sha,
                            row["use_code"])) and
                        row["document_locator"] and row["checked_at"] and
                        _account_active(conn, row["checked_by_actor_id"]) and
                        has_role(conn, row["checked_by_actor_id"],
                                 "source_rights_reviewer", domain) and
                        _grant_valid(conn, checker, at, strict_review))
        evidence.append(Evidence(row["id"], row["version_id"], row["source_record_sha256"],
                                 row["use_code"], row["material_scope"], row["channel"],
                                 row["territory"], verified,
                                 bool(row["revoked_at"] and _utc(row["revoked_at"]) <= at),
                                 row["valid_from"], row["valid_until"]))
    reviewers = []
    for reviewer_id in {row.actor_id for row in decisions}:
        event = _role_event(conn, reviewer_id, domain, at)
        account = conn.execute("SELECT a.active,ac.email_verified_at FROM actors a "
                               "JOIN accounts ac ON ac.actor_id=a.id WHERE a.id=?",
                               (reviewer_id,)).fetchone()
        attestations = [conn.execute("SELECT actor_id,conflict_declaration FROM "
                                     "kb_source_decision_attestations WHERE decision_id=?",
                                     (row.id,)).fetchone() for row in decisions
                        if row.actor_id == reviewer_id]
        clean = all(item and item["actor_id"] == reviewer_id and
                    item["conflict_declaration"] == "no_conflict" for item in attestations)
        reviewers.append(Reviewer(reviewer_id, domain, "source_rights_reviewer",
                                  bool(account and account["active"]),
                                  bool(account and account["email_verified_at"]),
                                  bool(_grant_valid(conn, event, at, strict_review) and
                                       has_role(conn, reviewer_id, "source_rights_reviewer", domain)),
                                  bool(event and event["action"] == "revoke"), not clean,
                                  event["valid_until"] if event else None))
    return evaluate(Snapshot(subject, baseline_verified), subject, version,
                    decisions, tuple(evidence), tuple(reviewers), at.isoformat())


def evaluate_source_use(database, package_id, source_code, use_code, actor_id, session_id,
                        strict_review=False):
    """One database snapshot with current session and operator visibility checks."""
    if use_code not in ("link", "excerpt", "adaptation", "public_display", "export"):
        raise SourceUseReadHidden("hidden")
    with database.connection() as conn:
        if database.postgres:
            conn.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        else:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
        try:
            return _reader(conn, package_id, source_code, use_code, actor_id,
                           session_id, datetime.now(timezone.utc), strict_review)
        finally:
            conn.rollback()
