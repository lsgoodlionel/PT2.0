"""Synthetic server-fact tests; no production data or database writes."""
from dataclasses import replace
import unittest

from source_use_evaluator import Decision, Evidence, Reviewer, Snapshot, Subject, Version, evaluate


NOW = "2026-12-05T12:00:00Z"
START = "2026-12-01T00:00:00Z"


def facts(use="public_display"):
    subject = Subject("P1", "a" * 64, "P0", "b" * 64, "v0.3", "S1", "c" * 64,
                      "work-v1", "archive://source-v1", "domain-a", "author", use,
                      "pages-1-2", "public-site" if use != "export" else "download",
                      "CN")
    version = Version("V1", subject.package_id, subject.package_digest,
                      subject.source_code, subject.source_record_digest,
                      subject.source_version_ref, subject.source_locator, True)
    decision = Decision("D1-" + use, subject.package_id, subject.package_digest,
                        subject.source_code, subject.source_record_digest,
                        subject.source_version_ref, use, "allow", "reviewer", None,
                        ("E1-" + use,), START)
    evidence = Evidence("E1-" + use, "V1", subject.source_record_digest, use,
                        subject.material_scope, subject.channel, subject.territory,
                        True, False, START)
    reviewer = Reviewer("reviewer", "domain-a", "source_rights_reviewer",
                        True, True, True, False, False)
    return Snapshot(subject, True), subject, version, (decision,), (evidence,), (reviewer,)


def run_case(snapshot=None, subject=None, version=None, decisions=None,
             evidence=None, reviewers=None, use="public_display"):
    original = facts(use)
    items = (snapshot, subject, version, decisions, evidence, reviewers)
    return evaluate(*(default if value is None else value for value, default in zip(items, original)), NOW)


class SourceUseEvaluatorTest(unittest.TestCase):
    def test_exact_display_allow(self):
        result = run_case()
        self.assertEqual((result.allowed, result.reason, result.publication_effect),
                         (True, "allowed", False))

    def test_display_does_not_grant_export(self):
        snap, subject, version, display, proof, reviewer = facts()
        export = replace(subject, use_code="export", channel="download")
        result = evaluate(Snapshot(export, True), export, version, display, proof,
                          reviewer, NOW)
        self.assertEqual((result.allowed, result.reason),
                         (False, "source_use_decision_missing"))
        self.assertTrue(evaluate(snap, subject, version, display, proof, reviewer, NOW).allowed)

    def test_export_is_independent_when_proven(self):
        self.assertTrue(run_case(use="export").allowed)

    def test_revoke_tip_never_falls_back(self):
        base = facts()
        revoke = replace(base[3][0], id="D2", verdict="revoke", supersedes_id="D1-public_display")
        result = run_case(decisions=base[3] + (revoke,))
        self.assertEqual(result.reason, "source_use_revoked")

    def test_deny_tip(self):
        base = facts()
        deny = replace(base[3][0], id="D2", verdict="deny", supersedes_id="D1-public_display")
        self.assertEqual(run_case(decisions=base[3] + (deny,)).reason, "source_use_denied")

    def test_expired_tip_never_falls_back(self):
        base = facts()
        expired = replace(base[3][0], id="D2", supersedes_id="D1-public_display",
                          valid_until="2026-12-05T12:00:00Z")
        self.assertEqual(run_case(decisions=base[3] + (expired,)).reason, "source_use_expired")

    def test_version_and_record_digest_exact(self):
        base = facts()
        self.assertEqual(run_case(version=replace(base[2], source_version_ref="work-v2")).reason,
                         "source_version_unverified")
        changed = replace(base[1], source_record_digest="d" * 64)
        self.assertEqual(evaluate(Snapshot(changed, True), changed, base[2],
                                  base[3], base[4], base[5], NOW).reason,
                         "source_version_unverified")

    def test_baseline_and_locator_exact(self):
        base = facts()
        self.assertEqual(run_case(snapshot=Snapshot(base[1], False)).reason,
                         "baseline_conflict")
        self.assertEqual(run_case(version=replace(base[2], locator="changed")).reason,
                         "source_version_unverified")

    def test_unverified_or_revoked_version(self):
        base = facts()
        for version in (replace(base[2], verified=False), replace(base[2], revoked=True)):
            self.assertEqual(run_case(version=version).reason, "source_version_unverified")

    def test_evidence_expired_revoked_or_wrong_use(self):
        base = facts()
        for proof in (replace(base[4][0], valid_until=NOW),
                      replace(base[4][0], revoked=True),
                      replace(base[4][0], use_code="export"),
                      replace(base[4][0], material_scope="other-pages")):
            self.assertEqual(run_case(evidence=(proof,)).reason,
                             "authority_evidence_unverified")

    def test_free_text_or_missing_evidence_cannot_allow(self):
        base = facts()
        self.assertEqual(run_case(evidence=()).reason, "authority_evidence_unverified")
        self.assertEqual(run_case(decisions=(replace(base[3][0], evidence_ids=()),)).reason,
                         "authority_evidence_unverified")

    def test_role_revocation_wrong_domain_and_author(self):
        base = facts()
        for reviewer in (replace(base[5][0], grant_revoked=True),
                         replace(base[5][0], domain="domain-b"),
                         replace(base[5][0], account_active=False),
                         replace(base[5][0], conflict_declared=True)):
            self.assertEqual(run_case(reviewers=(reviewer,)).reason,
                             "reviewer_authority_unverified")
        self.assertEqual(run_case(decisions=(replace(base[3][0], actor_id="author"),)).reason,
                         "reviewer_authority_unverified")
        self.assertEqual(run_case(reviewers=base[5] + base[5]).reason,
                         "reviewer_authority_unverified")

    def test_chain_cross_key_and_multiple_root(self):
        base = facts()
        foreign = replace(base[3][0], id="F1", source_record_digest="e" * 64)
        crossed = replace(base[3][0], id="D2", supersedes_id="F1")
        self.assertEqual(run_case(decisions=(base[3][0], foreign, crossed)).reason,
                         "source_use_decision_conflict")
        root2 = replace(base[3][0], id="D2")
        self.assertEqual(run_case(decisions=(base[3][0], root2)).reason,
                         "source_use_decision_conflict")

    def test_orphan_and_fork(self):
        base = facts()
        orphan = replace(base[3][0], id="D2", supersedes_id="unknown")
        self.assertEqual(run_case(decisions=base[3] + (orphan,)).reason,
                         "source_use_decision_conflict")
        children = tuple(replace(base[3][0], id=id_, supersedes_id="D1-public_display")
                         for id_ in ("D2", "D3"))
        self.assertEqual(run_case(decisions=base[3] + children).reason,
                         "source_use_decision_conflict")

    def test_invalid_time_fails_closed(self):
        base = facts()
        invalid = replace(base[3][0], valid_from="2026-12-05")
        self.assertEqual(run_case(decisions=(invalid,)).reason, "invalid_server_fact")


if __name__ == "__main__":
    unittest.main()
