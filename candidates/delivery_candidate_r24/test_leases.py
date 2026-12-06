import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from delivery_candidate_r24.model import (
    Claim, FakeProvider, acknowledge, active_code, cancel, claim, connect,
    deliver, initialize, release, request, seed_old_challenge, snapshot,
)


NOW = 1000
END = 2000


class LeaseTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = str(Path(self.directory.name) / "lease.sqlite")
        initialize(self.path)
        seed_old_challenge(self.path, "old-code", expires_at=END)
        request(self.path, delivery_id="delivery-1", generation="generation-1",
                code="new-code", expires_at=END)
        self.provider = FakeProvider()
        self.payloads = {"delivery-1": "new-code"}

    def tearDown(self):
        self.directory.cleanup()

    def test_two_connections_have_one_current_claim(self):
        barrier = threading.Barrier(3)

        def compete(worker):
            barrier.wait()
            return claim(self.path, "delivery-1", worker_id=worker, now=NOW)

        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(compete, "worker-a")
            b = pool.submit(compete, "worker-b")
            barrier.wait()
            results = [a.result(), b.result()]
        self.assertEqual(sum(isinstance(result, Claim) for result in results), 1)
        self.assertIn("busy", results)
        self.assertTrue(active_code(self.path, "old-code", now=NOW))
        self.assertEqual(self.provider.calls, [])

    def test_expired_owner_cannot_ack_or_release_after_takeover(self):
        first = claim(self.path, "delivery-1", worker_id="worker-a", now=NOW,
                      lease_seconds=20)
        self.assertEqual(claim(self.path, "delivery-1", worker_id="worker-b",
                               now=NOW + 19), "busy")
        second = claim(self.path, "delivery-1", worker_id="worker-b", now=NOW + 20)
        self.assertIsInstance(second, Claim)
        self.assertGreater(second.token, first.token)
        self.assertEqual(acknowledge(self.path, first, now=NOW + 20), "stale_claim")
        self.assertEqual(release(self.path, first, now=NOW + 20), "stale_claim")
        self.assertTrue(active_code(self.path, "old-code", now=NOW + 20))
        self.assertFalse(active_code(self.path, "new-code", now=NOW + 20))
        self.assertEqual(acknowledge(self.path, second, now=NOW + 20), "accepted")
        self.assertFalse(active_code(self.path, "old-code", now=NOW + 20))
        self.assertTrue(active_code(self.path, "new-code", now=NOW + 20))

    def test_expired_owner_cannot_ack_even_before_takeover(self):
        first = claim(self.path, "delivery-1", worker_id="worker-a", now=NOW,
                      lease_seconds=10)
        self.assertEqual(acknowledge(self.path, first, now=NOW + 10), "stale_claim")
        self.assertEqual(release(self.path, first, now=NOW + 10), "stale_claim")
        self.assertTrue(active_code(self.path, "old-code", now=NOW + 10))
        self.assertIsInstance(claim(self.path, "delivery-1", worker_id="worker-b",
                                  now=NOW + 10), Claim)

    def test_provider_accepted_then_worker_crash_is_idempotent(self):
        first = claim(self.path, "delivery-1", worker_id="worker-a", now=NOW,
                      lease_seconds=10)
        self.assertEqual(self.provider.send("delivery-1", self.payloads["delivery-1"]), "accepted")
        self.assertTrue(active_code(self.path, "old-code", now=NOW))
        self.assertEqual(snapshot(self.path, "delivery-1")["state"], "leased")
        second = claim(self.path, "delivery-1", worker_id="worker-b", now=NOW + 10)
        self.assertEqual(self.provider.send("delivery-1", self.payloads["delivery-1"]), "accepted")
        self.assertEqual(len(self.provider.accepted), 1)
        self.assertEqual(acknowledge(self.path, first, now=NOW + 10), "stale_claim")
        self.assertTrue(active_code(self.path, "old-code", now=NOW + 10))
        self.assertEqual(acknowledge(self.path, second, now=NOW + 10), "accepted")
        self.assertTrue(active_code(self.path, "new-code", now=NOW + 10))

    def test_limited_retry_and_delay_keep_old_challenge(self):
        first = claim(self.path, "delivery-1", worker_id="worker-a", now=NOW,
                      max_claims=2)
        self.assertEqual(release(self.path, first, now=NOW, retry_delay=10), "retry")
        self.assertEqual(claim(self.path, "delivery-1", worker_id="worker-b",
                               now=NOW + 9, max_claims=2), "retry_wait")
        second = claim(self.path, "delivery-1", worker_id="worker-b",
                       now=NOW + 10, max_claims=2)
        self.assertIsInstance(second, Claim)
        self.assertEqual(release(self.path, second, now=NOW + 10), "retry")
        self.assertEqual(claim(self.path, "delivery-1", worker_id="worker-c",
                               now=NOW + 10, max_claims=2), "attempts_exhausted")
        self.assertEqual(snapshot(self.path, "delivery-1")["state"], "failed")
        self.assertTrue(active_code(self.path, "old-code", now=NOW + 10))
        self.assertEqual(self.provider.calls, [])

    def test_cancel_while_leased_fences_late_ack(self):
        first = claim(self.path, "delivery-1", worker_id="worker-a", now=NOW)
        self.assertEqual(cancel(self.path, "delivery-1"), 1)
        self.assertEqual(acknowledge(self.path, first, now=NOW), "stale_claim")
        self.assertEqual(snapshot(self.path, "delivery-1")["state"], "cancelled")
        self.assertTrue(active_code(self.path, "old-code", now=NOW))

    def test_wrapper_limited_failed_calls(self):
        self.provider.fail = True
        self.assertEqual(deliver(self.path, self.provider, self.payloads, "delivery-1",
                                 now=NOW, max_claims=2), "retry")
        self.assertEqual(deliver(self.path, self.provider, self.payloads, "delivery-1",
                                 now=NOW, max_claims=2), "retry")
        self.assertEqual(deliver(self.path, self.provider, self.payloads, "delivery-1",
                                 now=NOW, max_claims=2), "attempts_exhausted")
        self.assertEqual(self.provider.calls, ["delivery-1", "delivery-1"])
        self.assertTrue(active_code(self.path, "old-code", now=NOW))


if __name__ == "__main__":
    unittest.main()
