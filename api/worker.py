"""Opt-in isolated H01 signed worker. Default product worker is closed."""

import json
import hmac
import os
import secrets
import signal
import stat
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ptbe.db import Database
from ptbe.h01_delivery_candidate import (KeyRingEnvelope, LocalOaepEnvelope,
                                         SignedFakeProvider, SignedReceiptVerifier)
from ptbe.h01_signed_worker_candidate import deliver_signed


def utc_now():
    return datetime.now(timezone.utc)


def _private_bytes(path):
    source = Path(path)
    info = source.stat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
        raise RuntimeError("worker key file is not private")
    data = source.read_bytes()
    if len(data) < 32:
        raise RuntimeError("worker key file is unavailable")
    return data


@dataclass(frozen=True)
class WorkerConfig:
    database_url: str
    keyring_path: Path
    signing_key_path: Path
    verifier_key_path: Path
    signing_key_id: str
    poll_seconds: float
    fake_delay_seconds: float


def require_worker_config(env=None):
    values = os.environ if env is None else env
    if (values.get("PTBE_H01_WORKER_CANDIDATE") != "1" or
            values.get("APP_ENV", "").lower() not in ("test", "development") or
            values.get("PTBE_H01_WORKER_PROVIDER") != "fake-signed"):
        raise RuntimeError("H01 worker is closed")
    database_url = values.get("PTBE_H01_WORKER_DATABASE_URL", "")
    if not database_url.startswith(("postgresql://", "postgres://")):
        raise RuntimeError("H01 worker requires isolated PostgreSQL")
    required = ("PTBE_H01_WORKER_KEYRING_JSON", "PTBE_H01_WORKER_SIGNING_KEY_FILE",
                "PTBE_H01_WORKER_VERIFIER_KEY_FILE", "PTBE_H01_WORKER_SIGNING_KEY_ID")
    if any(not values.get(name) for name in required):
        raise RuntimeError("H01 worker trusted adapter missing")
    try:
        poll = float(values.get("PTBE_H01_WORKER_POLL_SECONDS", "0.25"))
        delay = float(values.get("PTBE_H01_WORKER_FAKE_SEND_DELAY_SECONDS", "0"))
    except ValueError:
        raise RuntimeError("H01 worker policy invalid") from None
    if not (0.05 <= poll <= 5 and 0 <= delay <= 5):
        raise RuntimeError("H01 worker policy invalid")
    return WorkerConfig(database_url, Path(values[required[0]]),
                        Path(values[required[1]]), Path(values[required[2]]),
                        values[required[3]], poll, delay)


class DelayedSignedFakeProvider(SignedFakeProvider):
    def __init__(self, signing_key_id, signing_key, delay_seconds):
        super().__init__(signing_key_id, signing_key)
        self.delay_seconds = delay_seconds

    def send_signed(self, delivery_id, email, code, *, generation, code_hash, now):
        if self.delay_seconds:
            time.sleep(self.delay_seconds)
        return super().send_signed(delivery_id, email, code, generation=generation,
                                   code_hash=code_hash, now=now)


class WorkerDatabase(Database):
    """Runtime connection without owner migration or broad product readiness probes."""

    def __init__(self, url):
        if not url.startswith(("postgresql://", "postgres://")):
            raise RuntimeError("H01 worker requires PostgreSQL")
        self.path = url
        self.postgres = True
        self.verify_narrow_runtime()

    def verify_narrow_runtime(self):
        with self.connection() as conn:
            row = conn.execute("SELECT current_user AS actor,"
                               "pg_get_userbyid(c.relowner) AS owner "
                               "FROM pg_class c WHERE c.oid='public.h01_delivery'::regclass").fetchone()
            if not row or row["actor"] == row["owner"]:
                raise RuntimeError("H01 worker owner role refused")
            conn.execute("SELECT delivery_id,actor_id,purpose,code_hash,expires_at,state,"
                         "claim_count,lease_owner,lease_token,lease_until,next_retry_at,"
                         "recipient_email,ciphertext,key_id,generation,created_at "
                         "FROM h01_delivery WHERE 1=0")
            conn.execute("SELECT actor_id,email_verified_at FROM accounts WHERE 1=0")
            conn.execute("SELECT id,active FROM actors WHERE 1=0")
            conn.execute("SELECT actor_id,challenge_hash,issued_at,expires_at,"
                         "consumed_at,attempts FROM account_email_challenges WHERE 1=0")
            for table, privilege in (("account_email_challenges", "INSERT"),
                                     ("audit", "INSERT")):
                granted = conn.execute("SELECT has_table_privilege(current_user,?,?) AS ok",
                                       ("public." + table, privilege)).fetchone()
                if not granted["ok"]:
                    raise RuntimeError("H01 worker write grant missing")
            for table, columns in (("h01_delivery", ("state", "lease_owner", "lease_token",
                                                    "lease_until", "claim_count", "next_retry_at",
                                                    "receipt_digest", "ciphertext", "recipient_email",
                                                    "code_hash", "key_id")),
                                   ("account_email_challenges", ("challenge_hash", "issued_at",
                                                                 "expires_at", "consumed_at", "attempts"))):
                for column in columns:
                    granted = conn.execute("SELECT has_column_privilege(current_user,?,?,?) AS ok",
                                           ("public." + table, column, "UPDATE")).fetchone()
                    if not granted["ok"]:
                        raise RuntimeError("H01 worker column grant missing")


def _load_adapters(config):
    metadata = json.loads(config.keyring_path.read_text())
    envelopes = [LocalOaepEnvelope(item["public"], item["private"])
                 for item in metadata["keys"]]
    if any(stat.S_IMODE(item.private_key.stat().st_mode) & 0o077 for item in envelopes):
        raise RuntimeError("H01 private key permissions invalid")
    ring = KeyRingEnvelope(envelopes, active_key_id=metadata["active_key_id"])
    signing_key = _private_bytes(config.signing_key_path)
    verifier_key = _private_bytes(config.verifier_key_path)
    if not hmac.compare_digest(signing_key, verifier_key):
        raise RuntimeError("H01 fake receipt adapter keys mismatch")
    provider = DelayedSignedFakeProvider(config.signing_key_id, signing_key,
                                         config.fake_delay_seconds)
    verifier = SignedReceiptVerifier({config.signing_key_id: verifier_key})
    return ring, provider, verifier


def next_delivery(database, *, now):
    moment = now.isoformat().replace("+00:00", "Z")
    with database.connection() as conn:
        return conn.execute(
            "SELECT delivery_id,claim_count FROM h01_delivery WHERE "
            "((state='queued') OR (state='leased' AND lease_until<=?)) "
            "AND (next_retry_at IS NULL OR next_retry_at<=?) "
            "ORDER BY created_at,delivery_id LIMIT 1", (moment, moment)).fetchone()


def poll_once(database, envelope, provider, verifier, *, worker_id, now=None, clock=None):
    if verifier is None or not hasattr(provider, "send_signed"):
        return "unavailable"
    moment = now or utc_now()
    job = next_delivery(database, now=moment)
    if not job:
        return "idle"
    retry_delay = min(2 ** (min(job["claim_count"], 4) + 1), 30)
    return deliver_signed(database, job["delivery_id"], envelope, provider, verifier,
                          now=moment, worker_id=worker_id,
                          retry_delay_seconds=retry_delay, clock=clock)


def run_loop(config, *, stop_event=None):
    database = WorkerDatabase(config.database_url)
    envelope, provider, verifier = _load_adapters(config)
    stop_event = stop_event or threading.Event()
    worker_id = secrets.token_hex(12)
    while not stop_event.is_set():
        result = poll_once(database, envelope, provider, verifier, worker_id=worker_id,
                           clock=utc_now)
        if result == "unavailable":
            raise RuntimeError("H01 trusted adapter unavailable")
        if result not in ("accepted", "idle", "busy", "retry_wait", "not_queued",
                          "expired", "retry", "receipt_rejected", "payload_unavailable",
                          "attempts_exhausted", "stale_claim", "not_eligible"):
            raise RuntimeError("H01 worker unexpected result")
        if result != "accepted":
            stop_event.wait(config.poll_seconds)


def main():
    if os.environ.get("PTBE_H01_WORKER_CANDIDATE") != "1":
        print("H01 worker disabled", flush=True)
        return 0
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda _sig, _frame: stopped.set())
    signal.signal(signal.SIGINT, lambda _sig, _frame: stopped.set())
    try:
        config = require_worker_config()
        run_loop(config, stop_event=stopped)
    except Exception as exc:
        print("H01 worker closed: " + type(exc).__name__, file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
