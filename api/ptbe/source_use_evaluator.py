"""Pure, fail-closed source-use evaluation for isolated synthetic inputs.

No database, HTTP, export, or publication integration is present here. The
caller must load version, evidence, and reviewer facts from trusted server
records in one consistent read snapshot. Candidate package assertions cannot
be passed as verified facts in a production adapter.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal


USES = frozenset({"link", "excerpt", "adaptation", "public_display", "export"})


@dataclass(frozen=True)
class Subject:
    package_id: str
    package_digest: str
    base_package_id: str
    base_digest: str
    base_version: str
    source_code: str
    source_record_digest: str
    source_version_ref: str
    source_locator: str
    domain: str
    author_id: str
    use_code: str
    material_scope: str
    channel: str
    territory: str


@dataclass(frozen=True)
class Snapshot:
    """Current staged state and exact, independently checked baseline."""
    subject: Subject
    baseline_verified: bool


@dataclass(frozen=True)
class Version:
    version_id: str
    package_id: str
    package_digest: str
    source_code: str
    source_record_digest: str
    source_version_ref: str
    locator: str
    verified: bool
    revoked: bool = False


@dataclass(frozen=True)
class Decision:
    id: str
    package_id: str
    package_digest: str
    source_code: str
    source_record_digest: str
    source_version_ref: str
    use_code: str
    verdict: Literal["allow", "deny", "revoke"]
    actor_id: str
    supersedes_id: str | None
    evidence_ids: tuple[str, ...]
    valid_from: str
    valid_until: str | None = None


@dataclass(frozen=True)
class Evidence:
    id: str
    version_id: str
    source_record_digest: str
    use_code: str
    material_scope: str
    channel: str
    territory: str
    verified: bool
    revoked: bool
    valid_from: str
    valid_until: str | None = None


@dataclass(frozen=True)
class Reviewer:
    actor_id: str
    domain: str
    role: str
    account_active: bool
    email_verified: bool
    grant_verified: bool
    grant_revoked: bool
    conflict_declared: bool
    expires_at: str | None = None


@dataclass(frozen=True)
class Result:
    allowed: bool
    reason: str
    decision_tip_id: str | None = None
    version_id: str | None = None
    publication_effect: bool = False


def _utc(value: str) -> datetime:
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("timestamp must contain timezone")
    return result.astimezone(timezone.utc)


def _current(start: str, end: str | None, at: datetime) -> bool:
    begin = _utc(start)
    finish = _utc(end) if end is not None else None
    return begin <= at and (finish is None or begin < finish and at < finish)


def _key(row: Decision) -> tuple[str, ...]:
    return (row.package_id, row.package_digest, row.source_code,
            row.source_record_digest, row.source_version_ref, row.use_code)


def evaluate(
    snapshot: Snapshot,
    current: Subject,
    version: Version | None,
    decisions: tuple[Decision, ...],
    evidence: tuple[Evidence, ...],
    reviewers: tuple[Reviewer, ...],
    at_utc: str,
) -> Result:
    """Evaluate one use; all records are trusted synthetic server-side facts.

    Decisions may include other uses and source digests so the caller can
    provide a whole bucket. No call or mutation leaves this function.
    """
    try:
        at = _utc(at_utc)
        if current.use_code not in USES:
            return Result(False, "use_code_invalid")
        if not snapshot.baseline_verified or snapshot.subject != current:
            return Result(False, "baseline_conflict")
        expected_version = (current.package_id, current.package_digest,
                            current.source_code, current.source_record_digest,
                            current.source_version_ref, current.source_locator)
        if (version is None or not version.verified or version.revoked or
                not version.version_id or
                (version.package_id, version.package_digest, version.source_code,
                 version.source_record_digest, version.source_version_ref,
                 version.locator) != expected_version):
            return Result(False, "source_version_unverified")

        # Load the complete package/source/use bucket to detect cross-key
        # predecessor references. Other uses remain independent.
        bucket = [row for row in decisions if
                  (row.package_id, row.package_digest, row.source_code, row.use_code) ==
                  (current.package_id, current.package_digest, current.source_code,
                   current.use_code)]
        exact_key = (current.package_id, current.package_digest, current.source_code,
                     current.source_record_digest, current.source_version_ref,
                     current.use_code)
        chain = [row for row in bucket if _key(row) == exact_key]
        if not chain:
            return Result(False, "source_use_decision_missing", version_id=version.version_id)
        by_id = {row.id: row for row in bucket}
        if (len(by_id) != len(bucket) or not all(row.id for row in bucket) or
                any(row.supersedes_id and row.supersedes_id in by_id and
                    _key(by_id[row.supersedes_id]) != _key(row) for row in bucket)):
            return Result(False, "source_use_decision_conflict", version_id=version.version_id)
        roots = [row for row in chain if row.supersedes_id is None]
        if len(roots) != 1:
            return Result(False, "source_use_decision_conflict", version_id=version.version_id)
        successors: dict[str, Decision] = {}
        for row in chain:
            if row.supersedes_id is None:
                continue
            if row.supersedes_id not in by_id or row.supersedes_id in successors:
                return Result(False, "source_use_decision_conflict", version_id=version.version_id)
            successors[row.supersedes_id] = row
        seen = set()
        tip = roots[0]
        while tip.id not in seen:
            seen.add(tip.id)
            if tip.id not in successors:
                break
            tip = successors[tip.id]
        if tip.id not in seen or len(seen) != len(chain) or tip.id in successors:
            return Result(False, "source_use_decision_conflict", version_id=version.version_id)
        if tip.verdict == "deny":
            return Result(False, "source_use_denied", tip.id, version.version_id)
        if tip.verdict == "revoke":
            return Result(False, "source_use_revoked", tip.id, version.version_id)
        if tip.verdict != "allow":
            return Result(False, "source_use_decision_conflict", version_id=version.version_id)
        if not _current(tip.valid_from, tip.valid_until, at):
            return Result(False, "source_use_expired", tip.id, version.version_id)

        matches = [row for row in reviewers if row.actor_id == tip.actor_id and
                   row.domain == current.domain and row.role == "source_rights_reviewer"]
        reviewer = matches[0] if len(matches) == 1 else None
        if (reviewer is None or tip.actor_id == current.author_id or
                not reviewer.account_active or not reviewer.email_verified or
                not reviewer.grant_verified or reviewer.grant_revoked or
                reviewer.conflict_declared or
                reviewer.expires_at is not None and
                not _current("1970-01-01T00:00:00Z", reviewer.expires_at, at)):
            return Result(False, "reviewer_authority_unverified", tip.id, version.version_id)

        by_evidence = {row.id: row for row in evidence}
        if (not tip.evidence_ids or len(set(tip.evidence_ids)) != len(tip.evidence_ids) or
                len(by_evidence) != len(evidence)):
            return Result(False, "authority_evidence_unverified", tip.id, version.version_id)
        for evidence_id in tip.evidence_ids:
            row = by_evidence.get(evidence_id)
            if (row is None or not row.verified or row.revoked or
                    (row.version_id, row.source_record_digest, row.use_code,
                     row.material_scope, row.channel, row.territory) !=
                    (version.version_id, current.source_record_digest, current.use_code,
                     current.material_scope, current.channel, current.territory) or
                    not _current(row.valid_from, row.valid_until, at)):
                return Result(False, "authority_evidence_unverified", tip.id, version.version_id)
        return Result(True, "allowed", tip.id, version.version_id)
    except (TypeError, ValueError, OverflowError):
        return Result(False, "invalid_server_fact")
