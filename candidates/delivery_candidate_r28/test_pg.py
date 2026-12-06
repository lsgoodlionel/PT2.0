"""One disposable, networkless PostgreSQL container; only synthetic values."""

import hashlib
import json
import os
import secrets
import subprocess
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from delivery_candidate_r24.model import FakeProvider


NOW = 1000
END = 2000
IMAGE = "postgres:16-alpine"
SCHEMA = Path(__file__).with_name("pg_model.sql")
COMPOSE = Path(__file__).with_name("compose.pg.yml")
OLD_HASH = hashlib.sha256(b"synthetic-old-code").hexdigest()
NEW_HASH = hashlib.sha256(b"synthetic-new-code").hexdigest()


def command(args, *, input_text=None, env=None, check=True):
    result = subprocess.run(args, input=input_text, text=True, capture_output=True,
                            env=env, check=False, timeout=30)
    if check and result.returncode:
        raise AssertionError(f"command failed ({result.returncode}): {result.stderr[-500:]}")
    return result


class PGLeaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command(["docker", "image", "inspect", IMAGE])  # --pull=never below
        cls.project = f"pt2_be_r28_delivery_{os.getpid()}"
        cls.compose_env = os.environ.copy()
        cls.compose_env["PT2_SYNTH_PG_PASSWORD"] = secrets.token_hex(24)
        try:
            command(["docker", "compose", "-p", cls.project, "-f", str(COMPOSE),
                     "up", "-d", "--no-build", "--pull", "never"], env=cls.compose_env)
            cls.container = command(["docker", "compose", "-p", cls.project,
                                     "-f", str(COMPOSE), "ps", "-q", "db"],
                                    env=cls.compose_env).stdout.strip()
            if not cls.container:
                raise AssertionError("isolated Compose PostgreSQL container missing")
            mounts = json.loads(command(["docker", "inspect", "-f", "{{json .Mounts}}",
                                         cls.container]).stdout)
            assert len(mounts) == 1 and mounts[0].get("Type") == "volume"
            assert mounts[0].get("Name") == f"{cls.project}_db_data"
            network = command(["docker", "inspect", "-f", "{{.HostConfig.NetworkMode}}",
                               cls.container]).stdout.strip()
            assert network == "none"
            for _ in range(100):
                startup = command(["docker", "logs", cls.container], check=False)
                if "PostgreSQL init process complete" not in (startup.stdout + startup.stderr):
                    time.sleep(0.2)
                    continue
                ready = command(["docker", "exec", cls.container, "pg_isready", "-U",
                                 "postgres"], check=False)
                if ready.returncode == 0:
                    break
                time.sleep(0.2)
            else:
                raise AssertionError("isolated PostgreSQL did not become ready")
            cls.sql(SCHEMA.read_text())
        except BaseException:
            cls.stop_container()
            raise

    @classmethod
    def stop_container(cls):
        if getattr(cls, "project", None):
            command(["docker", "compose", "-p", cls.project, "-f", str(COMPOSE),
                     "down", "-v", "--remove-orphans"],
                    env=cls.compose_env, check=False)
            cls.container = None
            cls.project = None
            cls.compose_env = None

    @classmethod
    def tearDownClass(cls):
        cls.stop_container()

    @classmethod
    def sql(cls, sql, *, check=True):
        return command(["docker", "exec", "-i", cls.container, "psql", "-X", "-q",
                        "-t", "-A", "-F", "|", "-v", "ON_ERROR_STOP=1", "-U",
                        "postgres", "-d", "postgres"], input_text=sql, check=check)

    @classmethod
    def value(cls, sql):
        return cls.sql(sql).stdout.strip()

    def setUp(self):
        self.sql("TRUNCATE delivery,challenge,actor CASCADE;"
                 "INSERT INTO actor VALUES ('synthetic-actor');"
                 f"INSERT INTO challenge VALUES ('synthetic-actor','{OLD_HASH}','old',{END});"
                 "INSERT INTO delivery(delivery_id,actor_id,generation,code_hash,expires_at,state) "
                 f"VALUES ('delivery-1','synthetic-actor','generation-1','{NEW_HASH}',{END},'queued');")
        self.provider = FakeProvider()

    def claim(self, worker, now=NOW, lease=30, limit=3):
        output = self.value("SELECT status,coalesce(token::text,'') FROM "
                            f"claim_delivery('delivery-1','{worker}',{now},{lease},{limit});")
        status, token = output.split("|", 1)
        return status, int(token) if token else None

    def ack(self, worker, token, now=NOW, fault=False, check=True):
        sql = ("SELECT acknowledge_delivery('delivery-1',"
               f"'{worker}',{token},{now},{str(fault).lower()});")
        result = self.sql(sql, check=check)
        return result.stdout.strip() if check else result

    def old_active(self, now=NOW):
        return self.value("SELECT count(*) FROM challenge WHERE "
                          f"code_hash='{OLD_HASH}' AND expires_at>{now};") == "1"

    def new_active(self, now=NOW):
        return self.value("SELECT count(*) FROM challenge WHERE "
                          f"code_hash='{NEW_HASH}' AND expires_at>{now};") == "1"

    def state(self):
        return self.value("SELECT state FROM delivery WHERE delivery_id='delivery-1';")

    def test_two_pg_connections_compete_and_keep_old_code(self):
        barrier = threading.Barrier(3)

        def compete(worker):
            barrier.wait()
            output = self.value("SELECT pg_backend_pid(),status,coalesce(token::text,'') "
                                f"FROM claim_delivery('delivery-1','{worker}',{NOW},30,3);")
            pid, status, token = output.split("|", 2)
            return pid, status, token

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(compete, "worker-a")
            second = pool.submit(compete, "worker-b")
            barrier.wait()
            results = [first.result(), second.result()]
        self.assertNotEqual(results[0][0], results[1][0])
        self.assertEqual(sorted(result[1] for result in results), ["busy", "claimed"])
        self.assertTrue(self.old_active())
        self.assertFalse(self.new_active())

    def test_timeout_takeover_rejects_late_owner(self):
        self.assertEqual(self.claim("worker-a", lease=10), ("claimed", 1))
        self.assertEqual(self.claim("worker-b", now=NOW + 9), ("busy", None))
        self.assertEqual(self.ack("worker-a", 1, now=NOW + 10), "stale_claim")
        self.assertEqual(self.claim("worker-b", now=NOW + 10), ("claimed", 2))
        self.assertEqual(self.ack("worker-a", 1, now=NOW + 10), "stale_claim")
        self.assertEqual(self.value("SELECT release_delivery('delivery-1','worker-a',1,1010,0);"),
                         "stale_claim")
        self.assertTrue(self.old_active(NOW + 10))
        self.assertEqual(self.ack("worker-b", 2, now=NOW + 10), "accepted")
        self.assertFalse(self.old_active(NOW + 10))
        self.assertTrue(self.new_active(NOW + 10))

    def test_provider_accept_then_ack_fault_retry_same_id(self):
        self.assertEqual(self.claim("worker-a", lease=10), ("claimed", 1))
        self.provider.send("delivery-1", "synthetic-new-code")
        failure = self.ack("worker-a", 1, fault=True, check=False)
        self.assertNotEqual(failure.returncode, 0)
        self.assertIn("synthetic_ack_fault", failure.stderr)
        self.assertEqual(self.state(), "leased")
        self.assertTrue(self.old_active())
        self.assertFalse(self.new_active())
        self.assertEqual(self.claim("worker-b", now=NOW + 10), ("claimed", 2))
        self.provider.send("delivery-1", "synthetic-new-code")
        self.assertEqual(len(self.provider.accepted), 1)
        self.assertEqual(self.ack("worker-b", 2, now=NOW + 10), "accepted")
        self.assertTrue(self.new_active(NOW + 10))

    def test_cancel_expiry_and_limited_retry_keep_old(self):
        self.assertEqual(self.claim("worker-a"), ("claimed", 1))
        self.value("UPDATE delivery SET state='cancelled',lease_owner=NULL,lease_until=NULL "
                   "WHERE delivery_id='delivery-1';")
        self.assertEqual(self.ack("worker-a", 1), "stale_claim")
        self.assertTrue(self.old_active())
        self.sql("UPDATE delivery SET state='queued',claim_count=0,lease_token=0 "
                 "WHERE delivery_id='delivery-1';")
        self.assertEqual(self.claim("worker-a", limit=1), ("claimed", 1))
        self.assertEqual(self.value("SELECT release_delivery('delivery-1','worker-a',1,1000,5);"),
                         "retry")
        self.assertEqual(self.claim("worker-b", now=NOW + 4, limit=1), ("retry_wait", None))
        self.assertEqual(self.claim("worker-b", now=NOW + 5, limit=1),
                         ("attempts_exhausted", None))
        self.assertTrue(self.old_active())
        self.sql("UPDATE delivery SET state='queued',claim_count=0,lease_token=0,"
                 "next_retry_at=0 WHERE delivery_id='delivery-1';")
        self.assertEqual(self.claim("worker-a"), ("claimed", 1))
        self.assertEqual(self.ack("worker-a", 1, now=END), "expired")
        self.assertTrue(self.old_active())

    def test_missing_clock_cannot_activate(self):
        self.assertEqual(self.claim("worker-a"), ("claimed", 1))
        self.assertEqual(self.value("SELECT acknowledge_delivery("
                                    "'delivery-1','worker-a',1,NULL,false);"),
                         "invalid_clock")
        self.assertTrue(self.old_active())
        self.assertFalse(self.new_active())
        self.assertNotEqual(self.sql("SELECT status FROM claim_delivery("
                                     "'delivery-1','worker-b',NULL,30,3);",
                                     check=False).returncode, 0)


if __name__ == "__main__":
    unittest.main()
