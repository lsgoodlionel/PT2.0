"""Read-only SQLite adapter over isolated synthetic source-rights records.

This is a migration-shape exercise, not a production adapter. All sim_ tables
are test-only; the 012 decision row shape is represented without trusting its
legacy free-text authority_evidence_refs_json.
"""
from __future__ import annotations

import sqlite3

from source_use_evaluator import (Decision, Evidence, Result, Reviewer, Snapshot,
                                  Subject, Version, _utc, evaluate)


def _one(rows):
    return rows[0] if len(rows) == 1 else None


def _sha(value):
    return isinstance(value, str) and len(value) == 64 and all(
        character in "0123456789abcdef" for character in value)


def _subject(row, use_code: str) -> Subject:
    return Subject(row["package_id"], row["digest_sha256"], row["base_package_id"],
                   row["base_digest_sha256"], row["base_package_version"],
                   row["source_code"], row["source_record_sha256"],
                   row["source_version_ref"], row["source_locator"],
                   row["domain_code"], row["author_id"], use_code,
                   row["material_scope"],
                   "download" if use_code == "export" else "public-site",
                   row["territory"])


def _read(conn: sqlite3.Connection, package_id: str, use_code: str,
          at_utc: str) -> Result:
    packages = conn.execute("SELECT * FROM sim_packages WHERE package_id=?",
                            (package_id,)).fetchall()
    package = _one(packages)
    if package is None:
        return Result(False, "baseline_conflict")
    subject = _subject(package, use_code)
    baselines = conn.execute("SELECT * FROM sim_baselines WHERE package_id=?",
                             (subject.base_package_id,)).fetchall()
    base = _one(baselines)
    valid_base = bool(base and base["digest_sha256"] == subject.base_digest and
                      base["package_version"] == subject.base_version)
    snapshot = Snapshot(subject, valid_base)

    versions = conn.execute("SELECT * FROM sim_source_versions WHERE package_id=? "
                            "AND package_digest_sha256=? AND source_code=?",
                            (subject.package_id, subject.package_digest,
                             subject.source_code)).fetchall()
    exact_versions = [row for row in versions if
                      row["source_record_sha256"] == subject.source_record_digest and
                      row["source_version_ref"] == subject.source_version_ref and
                      row["version_locator"] == subject.source_locator]
    version_row = _one(exact_versions)
    version = None if version_row is None else Version(
        version_row["version_id"], version_row["package_id"],
        version_row["package_digest_sha256"], version_row["source_code"],
        version_row["source_record_sha256"], version_row["source_version_ref"],
        version_row["version_locator"],
        bool(_sha(version_row["content_sha256"]) and
             _sha(version_row["version_proof_sha256"]) and
             version_row["verified_by_actor_id"] and version_row["checked_at"]),
        bool(version_row["revoked_at"] and _utc(version_row["revoked_at"]) <= _utc(at_utc)))

    rows = conn.execute("SELECT * FROM kb_source_use_decisions WHERE package_id=? "
                        "AND package_digest_sha256=? AND source_code=? AND use_code=?",
                        (subject.package_id, subject.package_digest,
                         subject.source_code, use_code)).fetchall()
    decision_ids = tuple(row["id"] for row in rows)
    links = {}
    if decision_ids:
        placeholders = ",".join("?" for _ in decision_ids)
        for row in conn.execute("SELECT * FROM sim_decision_evidence WHERE decision_id IN (" +
                                placeholders + ")", decision_ids):
            links.setdefault(row["decision_id"], []).append(row)
    decisions = tuple(Decision(row["id"], row["package_id"],
                               row["package_digest_sha256"], row["source_code"],
                               row["source_record_sha256"], row["source_version_ref"],
                               row["use_code"], row["decision"], row["actor_id"],
                               row["supersedes_decision_id"],
                               tuple(item["evidence_id"] for item in links.get(row["id"], ())),
                               row["valid_from"], row["valid_until"])
                      for row in rows)

    evidence_ids = tuple({item["evidence_id"] for group in links.values() for item in group})
    evidence = []
    if evidence_ids:
        placeholders = ",".join("?" for _ in evidence_ids)
        for row in conn.execute("SELECT * FROM sim_rights_evidence WHERE evidence_id IN (" +
                                placeholders + ")", evidence_ids):
            references = [item for group in links.values() for item in group
                          if item["evidence_id"] == row["evidence_id"]]
            digest_bound = all(item["evidence_sha256"] == row["evidence_sha256"]
                               for item in references)
            evidence.append(Evidence(
                row["evidence_id"], row["version_id"], row["source_record_sha256"],
                row["use_code"], row["material_scope"], row["channel"],
                row["territory"],
                bool(digest_bound and _sha(row["evidence_sha256"]) and
                     row["rights_holder"] and row["document_locator"] and
                     _sha(row["document_sha256"]) and row["checked_by_actor_id"] and
                     row["checked_at"] and
                     row["check_result"] == "verified"),
                bool(row["revoked_at"] and _utc(row["revoked_at"]) <= _utc(at_utc)),
                row["valid_from"], row["valid_until"]))

    reviewers = []
    for actor_id in {row.actor_id for row in decisions}:
        account = conn.execute("SELECT * FROM sim_accounts WHERE actor_id=?",
                               (actor_id,)).fetchone()
        events = conn.execute("SELECT * FROM sim_role_events WHERE actor_id=? "
                              "AND domain_code=? AND role='source_rights_reviewer' "
                              "ORDER BY seq", (actor_id, subject.domain)).fetchall()
        current_events = [event for event in events if _utc(event["valid_from"]) <= _utc(at_utc)]
        event = current_events[-1] if current_events else None
        attestations = conn.execute(
            "SELECT a.conflict_declaration FROM sim_decision_attestations a "
            "JOIN kb_source_use_decisions d ON d.id=a.decision_id "
            "WHERE d.actor_id=? AND d.package_id=? AND d.source_code=? AND d.use_code=?",
            (actor_id, subject.package_id, subject.source_code, use_code)).fetchall()
        owned = sum(row.actor_id == actor_id for row in decisions)
        clean_attestation = len(attestations) == owned and all(
            row["conflict_declaration"] == "no_conflict" for row in attestations)
        reviewers.append(Reviewer(
            actor_id, subject.domain, "source_rights_reviewer",
            bool(account and account["active"]),
            bool(account and account["email_verified_at"]),
            bool(event and event["action"] == "grant" and event["authority_ref"]
                 and event["event_actor_id"]),
            bool(event and event["action"] == "revoke"), not clean_attestation,
            event["valid_until"] if event else None))
    return evaluate(snapshot, subject, version, decisions, tuple(evidence),
                    tuple(reviewers), at_utc)


def evaluate_from_store(conn: sqlite3.Connection, package_id: str,
                        use_code: str, at_utc: str) -> Result:
    """One SQLite read snapshot; PRAGMA query_only forbids SQL writes."""
    if conn.in_transaction:
        raise ValueError("reader requires an idle connection")
    original_factory = conn.row_factory
    original_query_only = conn.execute("PRAGMA query_only").fetchone()[0]
    before = conn.total_changes
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        try:
            result = _read(conn, package_id, use_code, at_utc)
        except (sqlite3.Error, TypeError, ValueError, OverflowError):
            result = Result(False, "invalid_server_fact")
        if conn.total_changes != before:
            raise AssertionError("read adapter mutated its database")
        return result
    finally:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        conn.execute("PRAGMA query_only=" + str(original_query_only))
        conn.row_factory = original_factory
