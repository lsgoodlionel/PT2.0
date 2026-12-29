"""Cross-domain candidate review on a disposable PostgreSQL database."""
import hashlib
import json
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from ptbe.db import Database
from ptbe.domain import now
from ptbe.kb_review import admin_decision, begin_review, professional_decision, review_status


@unittest.skipUnless(os.getenv("PT2_L07_DISPOSABLE") == "1", "requires isolated PostgreSQL")
class DomainReview(unittest.TestCase):
    def setUp(self):
        self.db = Database(os.environ["PTBE_DATABASE_URL"])
        self.assertTrue(self.db.postgres)
        self.package = "trial-" + uuid4().hex
        self.digest = hashlib.sha256(self.package.encode()).hexdigest()
        self.domains = ["engineering", "materials"]
        self.actors = {}
        for role in ["author", "admin", *self.domains]:
            actor = self.package + "-" + role
            self.actors[role] = actor
            self.db.add_password_account(actor, actor + "@example.invalid", uuid4().hex, 3)
            if role in self.domains:
                self.db.grant_role(actor, "professional_reviewer", role)
                self.db.grant_qualification(actor, role, 3)
        self.db.grant_role(self.actors["author"], "knowledge_editor", "*")
        self.db.grant_role(self.actors["admin"], "knowledge_admin", "*")
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO kb_staging_packages VALUES (?,?,?,?,?)",
                         (self.package, self.digest, "{}", "candidate_unreviewed", now()))
            conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                         (self.package, "concepts", 1, "trial-car", json.dumps({"domain_codes": self.domains})))
        begin_review(self.db, self.package, self.actors["author"], self.digest)

    def vote(self, domain):
        return professional_decision(self.db, self.package, domain, self.actors[domain],
                                     "approve", "Checked", ["trial"], self.digest)

    def test_last_two_domains_can_complete_together(self):
        with ThreadPoolExecutor(2) as workers:
            with self.db.transaction() as gate:
                gate.execute("SELECT package_id FROM kb_package_review_sessions WHERE package_id=? FOR NO KEY UPDATE",
                             (self.package,))
                pid = gate.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]
                futures = [workers.submit(self.vote, domain) for domain in self.domains]
                until = time.monotonic() + 12
                while time.monotonic() < until:
                    with self.db.connection() as conn:
                        waiters = conn.execute(
                            "WITH RECURSIVE blocked(pid) AS (SELECT ?::int UNION "
                            "SELECT a.pid FROM pg_stat_activity a JOIN blocked b "
                            "ON b.pid=ANY(pg_blocking_pids(a.pid))) SELECT count(*)-1 AS n FROM blocked",
                            (pid,)).fetchone()["n"]
                    if waiters >= 2:
                        break
                    time.sleep(.05)
                else:
                    self.fail("Both reviewer transactions must overlap")
            for future in futures:
                future.result(timeout=10)
        self.assertEqual(review_status(self.db, self.package)["state"], "pending_admin")
        with self.db.connection() as conn:
            stored = conn.execute("SELECT state FROM kb_package_review_sessions WHERE package_id=?",
                                  (self.package,)).fetchone()
        self.assertEqual(stored["state"], "pending_admin")
        self.assertEqual(self.vote(self.domains[0])["state"], "pending_admin")
        result = admin_decision(self.db, self.package, self.actors["admin"], "approve", "Checked", ["trial"])
        self.assertEqual((result["state"], len(result["decisions"]), result["publications"]),
                         ("approved_internal", 3, 0))

    def test_stalled_package_with_both_decisions_is_reviewable(self):
        for domain in self.domains:
            self.vote(domain)
        with self.db.transaction() as conn:
            conn.execute("UPDATE kb_package_review_sessions SET state='pending_professional' WHERE package_id=?",
                         (self.package,))
        self.assertEqual(review_status(self.db, self.package)["state"], "pending_admin")
        result = admin_decision(self.db, self.package, self.actors["admin"], "approve", "Checked", ["trial"])
        self.assertEqual(result["state"], "approved_internal")
