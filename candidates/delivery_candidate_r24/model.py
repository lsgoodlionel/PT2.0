"""Synthetic SQLite outbox model. No account route, network, or real secret."""

import hashlib
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass


SCHEMA = """
CREATE TABLE actor (id TEXT PRIMARY KEY);
CREATE TABLE challenge (
  actor_id TEXT PRIMARY KEY REFERENCES actor(id), code_hash TEXT NOT NULL,
  generation TEXT NOT NULL, expires_at INTEGER NOT NULL
);
CREATE TABLE delivery (
  delivery_id TEXT PRIMARY KEY, actor_id TEXT NOT NULL REFERENCES actor(id),
  generation TEXT NOT NULL UNIQUE, code_hash TEXT NOT NULL,
  expires_at INTEGER NOT NULL, state TEXT NOT NULL
    CHECK(state IN ('queued','leased','accepted','cancelled','expired','failed')),
  attempts INTEGER NOT NULL DEFAULT 0, claim_count INTEGER NOT NULL DEFAULT 0,
  lease_owner TEXT, lease_token INTEGER NOT NULL DEFAULT 0, lease_until INTEGER,
  next_retry_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX delivery_actor_state ON delivery(actor_id,state);
"""


def connect(path):
    connection = sqlite3.connect(path, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def initialize(path):
    with connect(path) as conn:
        conn.executescript(SCHEMA)
        conn.execute("INSERT INTO actor(id) VALUES ('synthetic-actor')")


@contextmanager
def write_transaction(path):
    conn = connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def code_hash(code):
    return hashlib.sha256(code.encode()).hexdigest()


def seed_old_challenge(path, code, *, expires_at):
    with write_transaction(path) as conn:
        conn.execute("INSERT INTO challenge VALUES (?,?,?,?)",
                     ("synthetic-actor", code_hash(code), "old", expires_at))


def request(path, *, delivery_id, generation, code, expires_at, fault=None):
    """Commit intent only. The caller supplies a synthetic payload after commit."""
    with write_transaction(path) as conn:
        row = conn.execute("SELECT delivery_id FROM delivery WHERE actor_id=? AND state IN ('queued','leased')",
                           ("synthetic-actor",)).fetchone()
        if row:
            return row["delivery_id"]
        conn.execute("INSERT INTO delivery(delivery_id,actor_id,generation,code_hash,expires_at,state) "
                     "VALUES (?,?,?,?,?,'queued')",
                     (delivery_id, "synthetic-actor", generation, code_hash(code), expires_at))
        if fault:
            fault()
    return delivery_id


def active_code(path, code, *, now):
    with connect(path) as conn:
        row = conn.execute("SELECT code_hash,expires_at FROM challenge WHERE actor_id=?",
                           ("synthetic-actor",)).fetchone()
        return bool(row and row["expires_at"] > now and row["code_hash"] == code_hash(code))


def cancel(path, delivery_id):
    with write_transaction(path) as conn:
        return conn.execute("UPDATE delivery SET state='cancelled',lease_owner=NULL,lease_until=NULL "
                            "WHERE delivery_id=? AND state IN ('queued','leased')",
                            (delivery_id,)).rowcount


@dataclass(frozen=True)
class Claim:
    delivery_id: str
    worker_id: str
    token: int
    code_hash: str


def claim(path, delivery_id, *, worker_id, now, lease_seconds=30, max_claims=3):
    """BEGIN IMMEDIATE serializes contenders; token fences expired owners."""
    if not worker_id or lease_seconds <= 0 or max_claims <= 0:
        raise ValueError("invalid lease policy")
    with write_transaction(path) as conn:
        row = conn.execute("SELECT * FROM delivery WHERE delivery_id=?", (delivery_id,)).fetchone()
        if not row or row["state"] not in ("queued", "leased"):
            return "not_queued"
        if now >= row["expires_at"]:
            conn.execute("UPDATE delivery SET state='expired',lease_owner=NULL,lease_until=NULL "
                         "WHERE delivery_id=?", (delivery_id,))
            return "expired"
        if row["state"] == "leased" and row["lease_until"] is None:
            return "invalid_lease"
        if row["state"] == "leased" and row["lease_until"] > now:
            return "busy"
        if row["state"] == "queued" and row["next_retry_at"] > now:
            return "retry_wait"
        if row["claim_count"] >= max_claims:
            conn.execute("UPDATE delivery SET state='failed',lease_owner=NULL,lease_until=NULL "
                         "WHERE delivery_id=?", (delivery_id,))
            return "attempts_exhausted"
        token = row["lease_token"] + 1
        conn.execute("UPDATE delivery SET state='leased',lease_owner=?,lease_token=?,"
                     "lease_until=?,claim_count=claim_count+1 WHERE delivery_id=?",
                     (worker_id, token, now + lease_seconds, delivery_id))
        return Claim(delivery_id, worker_id, token, row["code_hash"])


def _is_current(row, ticket, now):
    return (_same_ticket(row, ticket) and row["lease_until"] is not None
            and row["lease_until"] > now)


def _same_ticket(row, ticket):
    return (row and row["state"] == "leased" and
            row["lease_owner"] == ticket.worker_id and
            row["lease_token"] == ticket.token)


def release(path, ticket, *, now, retry_delay=0, failed_attempt=True):
    """Only the current claimant can schedule a retry or mark exhaustion."""
    with write_transaction(path) as conn:
        row = conn.execute("SELECT * FROM delivery WHERE delivery_id=?",
                           (ticket.delivery_id,)).fetchone()
        if not _is_current(row, ticket, now):
            return "stale_claim"
        conn.execute("UPDATE delivery SET state='queued',lease_owner=NULL,lease_until=NULL,"
                     "next_retry_at=?,attempts=attempts+? WHERE delivery_id=?",
                     (now + retry_delay, int(failed_attempt), ticket.delivery_id))
        return "retry"


def acknowledge(path, ticket, *, now, fault=None):
    """Recheck lease token, expiry, and cancellation in the activation txn."""
    with write_transaction(path) as conn:
        row = conn.execute("SELECT * FROM delivery WHERE delivery_id=?",
                           (ticket.delivery_id,)).fetchone()
        if not _same_ticket(row, ticket):
            return "stale_claim"
        if now >= row["expires_at"]:
            conn.execute("UPDATE delivery SET state='expired',lease_owner=NULL,lease_until=NULL "
                         "WHERE delivery_id=?", (ticket.delivery_id,))
            return "expired"
        if not _is_current(row, ticket, now):
            return "stale_claim"
        conn.execute("INSERT INTO challenge VALUES (?,?,?,?) ON CONFLICT(actor_id) "
                     "DO UPDATE SET code_hash=excluded.code_hash,generation=excluded.generation,"
                     "expires_at=excluded.expires_at",
                     (row["actor_id"], row["code_hash"], row["generation"], row["expires_at"]))
        conn.execute("UPDATE delivery SET state='accepted',lease_owner=NULL,lease_until=NULL "
                     "WHERE delivery_id=?", (ticket.delivery_id,))
        if fault:
            fault()
    return "accepted"


class ProviderTimeout(Exception):
    pass


class ProviderFailure(Exception):
    pass


class FakeProvider:
    """Records one physical acceptance per delivery ID; optional lost response."""

    def __init__(self):
        self.accepted = {}
        self.calls = []
        self.timeout_once_after_accept = False
        self.fail = False

    def send(self, delivery_id, payload):
        self.calls.append(delivery_id)
        if self.fail:
            raise ProviderFailure()
        if delivery_id in self.accepted:
            if self.accepted[delivery_id] != payload:
                raise ValueError("same delivery ID with different payload")
            return "accepted"
        self.accepted[delivery_id] = payload
        if self.timeout_once_after_accept:
            self.timeout_once_after_accept = False
            raise ProviderTimeout()
        return "accepted"


def deliver(path, provider, payloads, delivery_id, *, now, after_send_now=None,
            after_accept_fault=None, worker_id="synthetic-worker", lease_seconds=30,
            max_claims=3):
    """Retry the same ID; activate only after accepted response and DB commit."""
    ticket = claim(path, delivery_id, worker_id=worker_id, now=now,
                   lease_seconds=lease_seconds, max_claims=max_claims)
    if not isinstance(ticket, Claim):
        return ticket
    payload = payloads.get(delivery_id)
    if payload is None or code_hash(payload) != ticket.code_hash:
        release(path, ticket, now=now, failed_attempt=False)
        return "payload_unavailable"
    try:
        provider.send(delivery_id, payload)
    except (ProviderTimeout, ProviderFailure):
        released = release(path, ticket, now=now)
        return "retry" if released == "retry" else "not_queued"
    result = acknowledge(path, ticket,
                         now=after_send_now if after_send_now is not None else now,
                         fault=after_accept_fault)
    return "not_queued" if result == "stale_claim" else result


def snapshot(path, delivery_id):
    with connect(path) as conn:
        row = conn.execute("SELECT state,attempts FROM delivery WHERE delivery_id=?", (delivery_id,)).fetchone()
        return dict(row) if row else None
