import tempfile
import unittest
from pathlib import Path

from delivery_candidate_r24.model import (
    FakeProvider, active_code, cancel, connect, deliver, initialize,
    request, seed_old_challenge, snapshot,
)


NOW = 1000
END = 2000


def fault():
    raise RuntimeError("synthetic fault")


class DeliveryModelTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = str(Path(self.directory.name) / "outbox.sqlite")
        initialize(self.path)
        seed_old_challenge(self.path, "old-code", expires_at=END)
        self.provider = FakeProvider()
        self.payloads = {"delivery-1": "new-code"}

    def tearDown(self):
        self.directory.cleanup()

    def enqueue(self):
        return request(self.path, delivery_id="delivery-1", generation="generation-1",
                       code="new-code", expires_at=END)

    def test_before_commit_never_sends_and_old_code_survives(self):
        def before_commit_fault():
            with connect(self.path) as second_connection:
                visible = second_connection.execute("SELECT count(*) FROM delivery").fetchone()[0]
            self.assertEqual(visible, 0)
            self.assertEqual(self.provider.calls, [])
            fault()

        with self.assertRaises(RuntimeError):
            request(self.path, delivery_id="delivery-1", generation="generation-1",
                    code="new-code", expires_at=END, fault=before_commit_fault)
        self.assertEqual(self.provider.calls, [])
        self.assertIsNone(snapshot(self.path, "delivery-1"))
        self.assertTrue(active_code(self.path, "old-code", now=NOW))
        self.assertEqual(self.enqueue(), "delivery-1")
        self.assertEqual(self.provider.calls, [])
        self.assertTrue(active_code(self.path, "old-code", now=NOW))

    def test_failure_and_timeout_keep_old_code_retry_same_id(self):
        self.enqueue()
        self.provider.fail = True
        self.assertEqual(deliver(self.path, self.provider, self.payloads, "delivery-1", now=NOW), "retry")
        self.assertTrue(active_code(self.path, "old-code", now=NOW))
        self.provider.fail = False
        self.provider.timeout_once_after_accept = True
        self.assertEqual(deliver(self.path, self.provider, self.payloads, "delivery-1", now=NOW), "retry")
        self.assertTrue(active_code(self.path, "old-code", now=NOW))
        self.assertEqual(deliver(self.path, self.provider, self.payloads, "delivery-1", now=NOW), "accepted")
        self.assertEqual(len(self.provider.accepted), 1)
        self.assertEqual(snapshot(self.path, "delivery-1"), {"state": "accepted", "attempts": 2})
        self.assertTrue(active_code(self.path, "new-code", now=NOW))
        self.assertFalse(active_code(self.path, "old-code", now=NOW))
        self.assertEqual(deliver(self.path, self.provider, self.payloads, "delivery-1", now=NOW), "not_queued")

    def test_accepted_but_database_fault_rolls_back_activation(self):
        self.enqueue()
        with self.assertRaises(RuntimeError):
            deliver(self.path, self.provider, self.payloads, "delivery-1", now=NOW,
                    after_accept_fault=fault)
        self.assertEqual(snapshot(self.path, "delivery-1")["state"], "leased")
        self.assertTrue(active_code(self.path, "old-code", now=NOW))
        self.assertFalse(active_code(self.path, "new-code", now=NOW))
        self.assertEqual(deliver(self.path, self.provider, self.payloads, "delivery-1", now=NOW), "busy")
        self.assertEqual(deliver(self.path, self.provider, self.payloads, "delivery-1",
                                 now=NOW + 30, worker_id="recovery-worker"), "accepted")
        self.assertEqual(len(self.provider.accepted), 1)

    def test_cancel_before_or_during_send_does_not_activate(self):
        self.enqueue()
        self.assertEqual(cancel(self.path, "delivery-1"), 1)
        self.assertEqual(deliver(self.path, self.provider, self.payloads, "delivery-1", now=NOW), "not_queued")
        self.assertEqual(self.provider.calls, [])
        self.assertTrue(active_code(self.path, "old-code", now=NOW))

        request(self.path, delivery_id="delivery-2", generation="generation-2",
                code="newer-code", expires_at=END)
        self.payloads["delivery-2"] = "newer-code"
        outer = self

        class CancellingProvider(FakeProvider):
            def send(self, delivery_id, payload):
                result = super().send(delivery_id, payload)
                cancel(outer.path, delivery_id)
                return result

        racing = CancellingProvider()
        self.assertEqual(deliver(self.path, racing, self.payloads, "delivery-2", now=NOW), "not_queued")
        self.assertFalse(active_code(self.path, "newer-code", now=NOW))
        self.assertTrue(active_code(self.path, "old-code", now=NOW))

    def test_expiry_before_or_during_send_does_not_activate(self):
        self.enqueue()
        self.assertEqual(deliver(self.path, self.provider, self.payloads, "delivery-1", now=END), "expired")
        self.assertEqual(self.provider.calls, [])
        request(self.path, delivery_id="delivery-2", generation="generation-2",
                code="newer-code", expires_at=END + 1)
        self.payloads["delivery-2"] = "newer-code"
        self.assertEqual(deliver(self.path, self.provider, self.payloads, "delivery-2",
                                 now=NOW, after_send_now=END + 1), "expired")
        self.assertFalse(active_code(self.path, "newer-code", now=NOW))
        self.assertTrue(active_code(self.path, "old-code", now=NOW))

    def test_duplicate_enqueue_and_missing_payload(self):
        self.enqueue()
        self.assertEqual(request(self.path, delivery_id="different", generation="different",
                                 code="different", expires_at=END), "delivery-1")
        self.assertEqual(deliver(self.path, self.provider, {}, "delivery-1", now=NOW), "payload_unavailable")
        self.assertEqual(self.provider.calls, [])
        with connect(self.path) as conn:
            row = conn.execute("SELECT code_hash FROM delivery WHERE delivery_id='delivery-1'").fetchone()
        self.assertNotEqual(row["code_hash"], "new-code")


if __name__ == "__main__":
    unittest.main()
