"""Public proposal publication on a disposable PostgreSQL database."""
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi.testclient import TestClient

from ptbe.app import create_app
from ptbe.db import Database


@unittest.skipUnless(os.getenv("PT2_L05_DISPOSABLE") == "1", "requires isolated PostgreSQL")
class PublicationRace(unittest.TestCase):
    def setUp(self):
        url = os.environ["PTBE_DATABASE_URL"]
        self.assertTrue(url.startswith("postgresql://"))
        self.db = Database(url)
        self.client = self.enterContext(TestClient(create_app(url, allow_synthetic_auth=True)))
        self.prefix = uuid4().hex
        self.base = self.db.add_published_concept(self.prefix, "general", "Original", "Original")
        for actor in ("author", "reviewer", "admin"):
            self.db.add_actor(self.prefix + actor, self.prefix + actor)
        self.db.grant_role(self.prefix + "reviewer", "professional_reviewer", "general")
        self.db.grant_qualification(self.prefix + "reviewer", "general", 3)
        self.db.grant_role(self.prefix + "admin", "knowledge_admin", "*")

    def post(self, path, actor, payload, key=None):
        return self.client.post("/api/v1/proposals" + path, json=payload, headers={
            "Authorization": "Bearer " + self.prefix + actor, "Idempotency-Key": key or uuid4().hex})

    def reviewed_until(self, title, state):
        response = self.post("", "author", {"concept_id": self.prefix, "expected_revision_id": self.base,
                                            "title": title, "body": title, "evidence_refs": ["fixture"]})
        self.assertEqual(response.status_code, 201)
        item = response.json()
        for suffix, actor in (("submit", "author"), ("reviews", "reviewer"), ("admin-decision", "admin")):
            if item["state"] == state:
                break
            payload = {"expected_revision_id": item["revision_id"]}
            if suffix != "submit":
                payload.update(decision="approve", reason="Synthetic review", evidence_refs=["fixture"])
            response = self.post(f"/{item['proposal_id']}/{suffix}", actor, payload)
            self.assertEqual(response.status_code, 200)
            item = response.json()
        self.assertEqual(item["state"], state)
        return item

    def approved(self, title):
        return self.reviewed_until(title, "ready_to_publish")

    def publish(self, item, key):
        return self.post(f"/{item['proposal_id']}/publish", "admin",
                         {"expected_revision_id": item["revision_id"]}, key)

    def concurrent(self, jobs, *, proposal_id=None):
        # Hold the public head until both HTTP transactions overlap at a database lock.
        with ThreadPoolExecutor(max_workers=2) as pool:
            with self.db.transaction() as gate:
                if proposal_id is None:
                    gate.execute("SELECT id FROM concepts WHERE id=? FOR NO KEY UPDATE", (self.prefix,))
                    send = self.publish
                else:
                    gate.execute("SELECT id FROM proposals WHERE id=? FOR NO KEY UPDATE", (proposal_id,))
                    send = self.post
                futures = [pool.submit(send, *job) for job in jobs]
                deadline = time.monotonic() + 12
                while time.monotonic() < deadline:
                    with self.db.connection() as observer:
                        waiting = observer.execute(
                            "SELECT count(*) AS n FROM pg_stat_activity WHERE datname=current_database() "
                            "AND wait_event_type='Lock' AND cardinality(pg_blocking_pids(pid)) > 0"
                        ).fetchone()["n"]
                    if waiting >= 2:
                        break
                    time.sleep(0.05)
                else:
                    self.fail("publish transactions did not overlap")
            return [future.result(timeout=10) for future in futures]

    def test_two_reviewed_proposals_one_public_head(self):
        jobs = [(self.approved(title), uuid4().hex) for title in ("Revision A", "Revision B")]
        results = self.concurrent(jobs)
        self.assertCountEqual([r.status_code for r in results], [200, 409])
        for (proposal, key), response in zip(jobs, results):
            if response.status_code == 200:
                winner = response.json()["published_revision_id"]
                self.assertEqual(self.publish(proposal, key).json(), response.json())
            else:
                conflict = response.json()["error"]
                loser = proposal["proposal_id"]
        self.assertEqual((conflict["code"], conflict["current_revision_id"]), ("BASE_CONFLICT", winner))
        with self.db.connection() as conn:
            self.assertEqual(conn.execute("SELECT published_revision_id FROM concepts WHERE id=?",
                                          (self.prefix,)).fetchone()["published_revision_id"], winner)
            self.assertEqual(conn.execute("SELECT state FROM proposals WHERE id=?", (loser,)).fetchone()["state"],
                             "ready_to_publish")
            for sql, arg in (
                ("SELECT count(*) AS n FROM revisions WHERE base_revision_id=?", self.base),
                ("SELECT count(*) AS n FROM outbox WHERE aggregate_id=?", self.prefix),
                ("SELECT count(*) AS n FROM audit WHERE action='proposal.publish' AND actor_id=?", self.prefix + "admin"),
                ("SELECT count(*) AS n FROM idempotency WHERE action='proposal.publish' AND actor_id=?", self.prefix + "admin"),
            ):
                self.assertEqual(conn.execute(sql, (arg,)).fetchone()["n"], 1)

    def test_simultaneous_retry_returns_same_publication(self):
        job = (self.approved("Retry"), uuid4().hex)
        first, retry = self.concurrent([job, job])
        self.assertEqual((first.status_code, retry.status_code), (200, 200))
        self.assertEqual(first.json(), retry.json())

    def test_conflicting_decisions_on_same_review_revision(self):
        for state, suffix, actor, action, stage in (
            ("pending_professional", "reviews", "reviewer", "proposal.professional_review", "professional"),
            ("pending_admin", "admin-decision", "admin", "proposal.admin_decision", "admin"),
        ):
            with self.subTest(stage=stage):
                item = self.reviewed_until(stage, state)
                pid = item["proposal_id"]
                jobs = [(f"/{pid}/{suffix}", actor, {"expected_revision_id": item["revision_id"],
                         "decision": verdict, "reason": verdict, "evidence_refs": ["fixture"]}, uuid4().hex)
                        for verdict in ("approve", "reject")]
                replies = self.concurrent(jobs, proposal_id=pid)
                self.assertCountEqual([r.status_code for r in replies], [200, 409])
                winner = next(i for i, r in enumerate(replies) if r.status_code == 200)
                saved = replies[winner].json()
                error = replies[1-winner].json()["error"]
                self.assertEqual((error["code"], error["current_revision_id"]), ("REVISION_CONFLICT", saved["revision_id"]))
                self.assertEqual(self.post(*jobs[winner]).json(), saved)
                with self.db.connection() as conn:
                    decisions = conn.execute("SELECT decision FROM review_decisions WHERE proposal_id=? AND stage=?",
                                             (pid, stage)).fetchall()
                    self.assertEqual([r["decision"] for r in decisions], [jobs[winner][2]["decision"]])
                    self.assertEqual(conn.execute("SELECT count(*) AS n FROM audit WHERE target_id=? AND action=?",
                                                  (pid, action)).fetchone()["n"], 1)
                    self.assertEqual(conn.execute("SELECT published_revision_id FROM concepts WHERE id=?",
                                                  (self.prefix,)).fetchone()["published_revision_id"], self.base)
