"""Isolated SQLite tests of read snapshots and legacy 012 fail-closed behavior."""
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from snapshot_adapter import _read, evaluate_from_store


NOW = "2026-12-05T12:00:00Z"
START = "2026-12-01T00:00:00Z"
SCHEMA = Path(__file__).with_name("synthetic_schema.sql").read_text()


class SnapshotAdapterTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt2_source_snapshot_")
        self.path = os.path.join(self.temp.name, "synthetic.db")
        self.conn = sqlite3.connect(self.path, isolation_level=None)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.execute("INSERT INTO sim_baselines VALUES (?,?,?)", ("P0", "b" * 64, "v0.3"))
        self.conn.execute("INSERT INTO sim_packages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          ("P1", "a" * 64, "P0", "b" * 64, "v0.3", "S1", "c" * 64,
                           "work-v1", "archive://source-v1", "domain-a", "author",
                           "pages-1-2", "CN"))
        self.conn.execute("INSERT INTO kb_source_use_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          ("D1", "P1", "a" * 64, "S1", "c" * 64, "work-v1",
                           "public_display", "allow", "reviewer", START, None, None,
                           '[{"authority_ref":"legacy-free-text"}]'))
        self.conn.execute("INSERT INTO sim_accounts VALUES (?,?,?)",
                          ("reviewer", 1, START))

    def tearDown(self):
        self.conn.close()
        self.temp.cleanup()

    def query(self, use="public_display"):
        before = self.conn.total_changes
        result = evaluate_from_store(self.conn, "P1", use, NOW)
        self.assertEqual(self.conn.total_changes, before)
        self.assertFalse(self.conn.in_transaction)
        self.assertEqual(self.conn.execute("PRAGMA query_only").fetchone()[0], 0)
        return result

    def seed_trusted(self):
        self.conn.execute("INSERT INTO sim_source_versions VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                          ("V1", "P1", "a" * 64, "S1", "c" * 64, "work-v1",
                           "archive://source-v1", "e" * 64, "f" * 64,
                           "version-checker", START, None))
        self.conn.execute("INSERT INTO sim_rights_evidence VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          ("E1", "V1", "c" * 64, "public_display", "pages-1-2",
                           "public-site", "CN", "d" * 64, "rights-holder",
                           "archive://rights-v1", "1" * 64,
                           "rights-checker", START, "verified",
                           START, None, None))
        self.conn.execute("INSERT INTO sim_decision_evidence VALUES (?,?,?)",
                          ("D1", "E1", "d" * 64))
        self.conn.execute("INSERT INTO sim_role_events VALUES (?,?,?,?,?,?,?,?,?)",
                          (1, "reviewer", "domain-a", "source_rights_reviewer",
                           "grant", "grant-proof", "grant-admin", START, None))
        self.conn.execute("INSERT INTO sim_decision_attestations VALUES (?,?)",
                          ("D1", "no_conflict"))

    def test_old_012_free_text_does_not_grant(self):
        self.assertEqual(self.query().reason, "source_version_unverified")
        self.conn.execute("INSERT INTO sim_source_versions VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                          ("V1", "P1", "a" * 64, "S1", "c" * 64, "work-v1",
                           "archive://source-v1", "e" * 64, "f" * 64,
                           "version-checker", START, None))
        self.assertEqual(self.query().reason, "reviewer_authority_unverified")

    def test_full_synthetic_trusted_chain_and_read_only(self):
        self.seed_trusted()
        result = self.query()
        self.assertEqual((result.allowed, result.reason, result.publication_effect),
                         (True, "allowed", False))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM kb_source_use_decisions").fetchone()[0], 1)

    def test_display_allow_does_not_grant_export(self):
        self.seed_trusted()
        self.assertTrue(self.query().allowed)
        self.assertEqual(self.query("export").reason, "source_use_decision_missing")

    def test_evidence_link_digest_mismatch_fails(self):
        self.seed_trusted()
        self.conn.execute("UPDATE sim_decision_evidence SET evidence_sha256=?", ("e" * 64,))
        self.assertEqual(self.query().reason, "authority_evidence_unverified")

    def test_unverifiable_digest_shape_fails(self):
        self.seed_trusted()
        self.conn.execute("UPDATE sim_source_versions SET content_sha256='bad'")
        self.assertEqual(self.query().reason, "source_version_unverified")
        self.conn.execute("UPDATE sim_source_versions SET content_sha256=?", ("e" * 64,))
        self.conn.execute("UPDATE sim_rights_evidence SET document_sha256='bad'")
        self.assertEqual(self.query().reason, "authority_evidence_unverified")

    def test_evidence_revocation_fails_next_snapshot(self):
        self.seed_trusted()
        self.assertTrue(self.query().allowed)
        self.conn.execute("UPDATE sim_rights_evidence SET revoked_at=? WHERE evidence_id='E1'", (NOW,))
        self.assertEqual(self.query().reason, "authority_evidence_unverified")

    def test_role_revocation_fails_next_snapshot(self):
        self.seed_trusted()
        self.assertTrue(self.query().allowed)
        self.conn.execute("INSERT INTO sim_role_events VALUES (?,?,?,?,?,?,?,?,?)",
                          (2, "reviewer", "domain-a", "source_rights_reviewer",
                           "revoke", "revoke-proof", "revoke-admin", NOW, None))
        self.assertEqual(self.query().reason, "reviewer_authority_unverified")

    def test_missing_attestation_fails(self):
        self.seed_trusted()
        self.conn.execute("DELETE FROM sim_decision_attestations")
        self.assertEqual(self.query().reason, "reviewer_authority_unverified")

    def test_changed_source_or_baseline_fails(self):
        self.seed_trusted()
        self.conn.execute("UPDATE sim_packages SET source_record_sha256=?", ("e" * 64,))
        self.assertEqual(self.query().reason, "source_version_unverified")
        self.conn.execute("UPDATE sim_packages SET source_record_sha256=?", ("c" * 64,))
        self.conn.execute("UPDATE sim_baselines SET digest_sha256=?", ("f" * 64,))
        self.assertEqual(self.query().reason, "baseline_conflict")

    def test_duplicate_version_fails(self):
        self.seed_trusted()
        self.conn.execute("INSERT INTO sim_source_versions VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                          ("V2", "P1", "a" * 64, "S1", "c" * 64, "work-v1",
                           "archive://source-v1", "e" * 64, "f" * 64,
                           "version-checker", START, None))
        self.assertEqual(self.query().reason, "source_version_unverified")

    def test_malformed_stored_time_fails_closed(self):
        self.seed_trusted()
        self.conn.execute("UPDATE sim_role_events SET valid_from='not-a-time' WHERE seq=1")
        self.assertEqual(self.query().reason, "invalid_server_fact")

    def test_cross_key_legacy_predecessor_fails(self):
        self.seed_trusted()
        self.conn.execute("INSERT INTO kb_source_use_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          ("F1", "P1", "a" * 64, "S1", "e" * 64, "work-v1",
                           "public_display", "allow", "reviewer", START, None, None, "[]"))
        self.conn.execute("INSERT INTO kb_source_use_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          ("D2", "P1", "a" * 64, "S1", "c" * 64, "work-v1",
                           "public_display", "allow", "reviewer", START, None, "F1", "[]"))
        self.assertEqual(self.query().reason, "source_use_decision_conflict")

    def test_one_snapshot_then_revocation_visible_to_next(self):
        self.seed_trusted()
        reader = sqlite3.connect(self.path, isolation_level=None)
        writer = sqlite3.connect(self.path, isolation_level=None)
        reader.row_factory = sqlite3.Row
        reader.execute("PRAGMA query_only=ON")
        try:
            reader.execute("BEGIN")
            self.assertTrue(_read(reader, "P1", "public_display", NOW).allowed)
            writer.execute("UPDATE sim_rights_evidence SET revoked_at=? WHERE evidence_id='E1'",
                           (NOW,))
            # The in-flight request keeps a single snapshot; no mixed old/new facts.
            self.assertTrue(_read(reader, "P1", "public_display", NOW).allowed)
            reader.execute("ROLLBACK")
            self.assertEqual(self.query().reason, "authority_evidence_unverified")
        finally:
            if reader.in_transaction:
                reader.execute("ROLLBACK")
            writer.close()
            reader.close()


if __name__ == "__main__":
    unittest.main()
