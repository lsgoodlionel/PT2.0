import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from session_candidate_r28.service import (
    Request, SessionService, connect, initialize, write_transaction,
)


NOW = 1000
ORIGIN = "https://session-synthetic.invalid"


class SessionServiceTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = str(Path(self.directory.name) / "sessions.sqlite")
        initialize(self.path)
        self.service = SessionService(self.path, expected_origin=ORIGIN,
                                      cursor_secret=b"synthetic-cursor-secret-do-not-use")
        self.service.seed_actor("actor-a")
        self.service.seed_actor("actor-b")
        self.current = self.service.create_session("actor-a", now=NOW,
                                                   expires_at=NOW + 900)
        self.other = self.service.create_session("actor-a", now=NOW + 1,
                                                 expires_at=NOW + 900)
        self.foreign = self.service.create_session("actor-b", now=NOW + 1,
                                                   expires_at=NOW + 900)

    def tearDown(self):
        self.directory.cleanup()

    def request(self, session=None, *, key="synthetic-key", origin=ORIGIN,
                csrf_header=None, fetch_site="same-origin"):
        cookie, csrf, _ = session or self.current
        return Request(cookie, csrf, csrf if csrf_header is None else csrf_header,
                       origin, fetch_site, key)

    def audit_count(self):
        conn = connect(self.path)
        try:
            return conn.execute("SELECT count(*) FROM audit").fetchone()[0]
        finally:
            conn.close()

    def test_public_ids_current_first_pagination_and_safe_fields(self):
        for n in range(22):
            self.service.create_session("actor-a", now=NOW + 2 + n,
                                        expires_at=NOW + 900)
        current_hash = __import__("hashlib").sha256(self.current[0].encode()).hexdigest()
        page = self.service.list_sessions(self.request(), now=NOW + 40)
        self.assertEqual(page.status, 200)
        self.assertEqual(page.headers["Cache-Control"], "no-store")
        self.assertEqual(len(page.body["items"]), 20)
        self.assertTrue(page.body["items"][0]["is_current"])
        self.assertEqual(page.body["items"][0]["display_label"], "当前会话")
        self.assertEqual(len(self.current[2]), 22)
        self.assertNotEqual(self.current[2], current_hash)
        second = self.service.list_sessions(self.request(), now=NOW + 40,
                                            cursor=page.body["next_cursor"])
        self.assertEqual(second.status, 200)
        self.assertEqual(len(second.body["items"]), 4)
        self.assertIsNone(second.body["next_cursor"])
        all_rows = page.body["items"] + second.body["items"]
        self.assertEqual(len({row["session_id"] for row in all_rows}), 24)
        for row in all_rows:
            self.assertEqual(set(row), {"session_id", "is_current", "created_at",
                                        "expires_at", "display_label"})
            self.assertNotIn(self.current[0], repr(row))
            self.assertNotIn(self.current[1], repr(row))

    def test_single_revoke_next_request_401_current_kept(self):
        result = self.service.revoke_one(self.request(), self.other[2], now=NOW)
        self.assertEqual((result.status, result.body),
                         (200, {"revoked": True, "current_session_active": True}))
        self.assertEqual(self.service.protected_probe(self.request(self.other), now=NOW).status, 401)
        self.assertEqual(self.service.protected_probe(self.request(), now=NOW).status, 200)
        self.assertEqual(self.audit_count(), 1)
        self.assertEqual(self.service.revoke_one(self.request(), self.other[2], now=NOW).status, 200)
        self.assertEqual(self.audit_count(), 1)

    def test_foreign_unknown_same_404_current_409(self):
        foreign = self.service.revoke_one(self.request(), self.foreign[2], now=NOW)
        unknown = self.service.revoke_one(self.request(), "A" * 22, now=NOW)
        self.assertEqual(foreign, unknown)
        self.assertEqual(foreign.status, 404)
        self.assertEqual(foreign.headers["Cache-Control"], "no-store")
        current = self.service.revoke_one(self.request(), self.current[2], now=NOW)
        self.assertEqual(current.status, 409)
        self.assertEqual(current.body["error"]["code"], "SESSION_CURRENT_USE_LOGOUT")
        self.assertEqual(self.audit_count(), 0)

    def test_origin_csrf_and_idempotency_fail_without_mutation(self):
        bad_origin = self.service.revoke_one(self.request(origin="https://other.invalid"),
                                             self.other[2], now=NOW)
        bad_fetch = self.service.revoke_one(self.request(fetch_site="cross-site"),
                                            self.other[2], now=NOW)
        bad_csrf = self.service.revoke_one(self.request(csrf_header="wrong"),
                                           self.other[2], now=NOW)
        for result in (bad_origin, bad_fetch, bad_csrf):
            self.assertEqual(result.status, 403)
            self.assertEqual(result.headers["Cache-Control"], "no-store")
        no_key = self.service.revoke_one(self.request(key=""), self.other[2], now=NOW)
        self.assertEqual(no_key.status, 422)
        self.assertEqual(self.audit_count(), 0)
        self.assertEqual(self.service.protected_probe(self.request(self.other), now=NOW).status, 200)
        self.assertEqual(self.service.revoke_one(self.request(), self.other[2], now=NOW).status, 200)
        another = self.service.create_session("actor-a", now=NOW + 3, expires_at=NOW + 900)
        conflict = self.service.revoke_one(self.request(), another[2], now=NOW + 3)
        self.assertEqual(conflict.status, 409)
        self.assertEqual(conflict.body["error"]["code"], "IDEMPOTENCY_KEY_REUSED")
        self.assertEqual(self.service.protected_probe(self.request(another), now=NOW + 3).status, 200)

    def test_revoke_others_current_kept_and_login_order(self):
        result = self.service.revoke_others(self.request(), now=NOW + 2)
        self.assertEqual(result.body, {"completed": True, "current_session_active": True})
        self.assertEqual(self.service.protected_probe(self.request(self.other), now=NOW + 2).status, 401)
        self.assertEqual(self.service.protected_probe(self.request(), now=NOW + 2).status, 200)
        after = self.service.create_session("actor-a", now=NOW + 3, expires_at=NOW + 900)
        self.assertEqual(self.service.protected_probe(self.request(after), now=NOW + 3).status, 200)
        self.assertEqual(self.service.revoke_others(self.request(), now=NOW + 3).status, 200)
        self.assertEqual(self.service.protected_probe(self.request(after), now=NOW + 3).status, 200)
        next_result = self.service.revoke_others(self.request(key="new-key"), now=NOW + 4)
        self.assertEqual(next_result.status, 200)
        self.assertEqual(self.service.protected_probe(self.request(after), now=NOW + 4).status, 401)
        self.assertEqual(self.service.protected_probe(self.request(), now=NOW + 4).status, 200)

    def test_cursor_scoped_tamper_and_epoch_invalidation(self):
        page = self.service.list_sessions(self.request(), now=NOW, limit=1)
        cursor = page.body["next_cursor"]
        self.assertIsNotNone(cursor)
        forged = cursor[:-1] + ("A" if cursor[-1] != "A" else "B")
        self.assertEqual(self.service.list_sessions(self.request(), now=NOW, limit=1,
                                                    cursor=forged).status, 422)
        self.assertEqual(self.service.list_sessions(self.request(), now=NOW, limit=1,
                                                    cursor="!!!.???").status, 422)
        self.assertEqual(self.service.list_sessions(self.request(), now=NOW,
                                                    limit=51).status, 422)
        self.assertEqual(self.service.list_sessions(self.request(self.foreign), now=NOW,
                                                    cursor=cursor).status, 422)
        with write_transaction(self.path) as conn:
            conn.execute("UPDATE actors SET auth_epoch=auth_epoch+1 WHERE id='actor-a'")
        self.assertEqual(self.service.list_sessions(self.request(), now=NOW,
                                                    cursor=cursor).status, 401)

    def test_legacy_null_creation_is_last_and_safe(self):
        with write_transaction(self.path) as conn:
            conn.execute("UPDATE sessions SET created_at=NULL WHERE public_id=?",
                         (self.other[2],))
        result = self.service.list_sessions(self.request(), now=NOW)
        self.assertEqual(result.status, 200)
        self.assertEqual(result.body["items"][-1]["session_id"], self.other[2])
        self.assertIsNone(result.body["items"][-1]["created_at"])

    def test_two_connections_same_key_one_audit(self):
        barrier = threading.Barrier(3)

        def revoke():
            barrier.wait()
            return self.service.revoke_one(self.request(), self.other[2], now=NOW)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(revoke)
            second = pool.submit(revoke)
            barrier.wait()
            results = [first.result(), second.result()]
        self.assertEqual([result.status for result in results], [200, 200])
        self.assertEqual(self.audit_count(), 1)
        self.assertEqual(self.service.protected_probe(self.request(self.other), now=NOW).status, 401)


if __name__ == "__main__":
    unittest.main()
