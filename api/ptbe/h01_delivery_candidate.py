"""Isolated H01 intent and fake acceptance adapter; no product route or outbound mail."""

import hashlib
import hmac
import json
import secrets
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from .email_activation import ActivationRejected, normalize_email, stamp
from .passwords import hash_password


class ProviderTimeout(Exception):
    pass


class ProviderFailure(Exception):
    pass


class LocalOaepEnvelope:
    """Disposable RSA-OAEP test envelope; caller owns temporary private key."""

    def __init__(self, public_key, private_key):
        self.public_key = Path(public_key)
        self.private_key = Path(private_key)
        self.key_id = hashlib.sha256(self.public_key.read_bytes()).hexdigest()[:24]

    def encrypt(self, code):
        result = subprocess.run(
            ["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(self.public_key),
             "-pkeyopt", "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256"],
            input=code.encode(), capture_output=True, check=True,
        )
        return result.stdout

    def decrypt(self, ciphertext):
        result = subprocess.run(
            ["openssl", "pkeyutl", "-decrypt", "-inkey", str(self.private_key),
             "-pkeyopt", "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256"],
            input=bytes(ciphertext), capture_output=True, check=True,
        )
        return result.stdout.decode()


class KeyRingEnvelope:
    """Isolated configurable RSA key overlap; retired task keys fail closed."""

    def __init__(self, envelopes, *, active_key_id):
        self._keys = {item.key_id: item for item in envelopes}
        self.set_active(active_key_id)

    @property
    def key_id(self):
        return self._active

    def set_active(self, key_id):
        if key_id not in self._keys:
            raise KeyError("unknown envelope key")
        self._active = key_id

    def add(self, envelope):
        self._keys[envelope.key_id] = envelope

    def retire(self, key_id):
        if key_id == self._active:
            raise ValueError("cannot retire active key")
        self._keys.pop(key_id, None)

    def encrypt(self, code):
        return self._keys[self._active].encrypt(code)

    def decrypt_for(self, key_id, ciphertext):
        return self._keys[key_id].decrypt(ciphertext)


def _receipt_bytes(receipt):
    fields = {key: value for key, value in receipt.items() if key != "signature"}
    return json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()


class FakeReceiptProvider:
    """Memory-only fake: stable delivery ID accepts the same content once."""

    def __init__(self):
        self.accepted = {}
        self.fail_next = False
        self.timeout_after_accept_once = False

    def send(self, delivery_id, email, code):
        if self.fail_next:
            self.fail_next = False
            raise ProviderFailure()
        content = (email, code)
        if delivery_id in self.accepted:
            if self.accepted[delivery_id] != content:
                raise ValueError("stable delivery ID changed content")
        else:
            self.accepted[delivery_id] = content
        if self.timeout_after_accept_once:
            self.timeout_after_accept_once = False
            raise ProviderTimeout()
        return hashlib.sha256(delivery_id.encode()).hexdigest()

    def accept_count(self, delivery_id):
        return int(delivery_id in self.accepted)

    def total_accepts(self):
        return len(self.accepted)

    def code_for(self, delivery_id):
        return self.accepted[delivery_id][1]


class SignedFakeProvider(FakeReceiptProvider):
    """Memory-only test supplier with a stable task-bound signed acknowledgement."""

    def __init__(self, signing_key_id, signing_key):
        super().__init__()
        self.signing_key_id = signing_key_id
        self.signing_key = signing_key
        self.receipts = {}
        self.tamper_next_signature = False
        self.signed_at_override = None

    def send_signed(self, delivery_id, email, code, *, generation, code_hash, now):
        self.send(delivery_id, email, code)
        if delivery_id not in self.receipts:
            signed_at = self.signed_at_override or now
            issued = int(signed_at.timestamp())
            receipt = {"audience": "h01_activation", "delivery_id": delivery_id,
                       "generation": generation, "code_hash": code_hash,
                       "signed_at": issued, "expires_at": issued + 60,
                       "nonce": secrets.token_hex(16), "key_id": self.signing_key_id}
            receipt["signature"] = hmac.new(self.signing_key, _receipt_bytes(receipt),
                                            hashlib.sha256).hexdigest()
            self.receipts[delivery_id] = receipt
        receipt = self.receipts[delivery_id].copy()
        if self.tamper_next_signature:
            self.tamper_next_signature = False
            receipt["signature"] = "0" * 64
        return receipt

    def receipt_for(self, delivery_id):
        return self.receipts[delivery_id].copy()


class SignedReceiptVerifier:
    """Test-only trusted-key adapter. No client-supplied verification truth."""

    def __init__(self, keys):
        self._keys = dict(keys)

    def add(self, key_id, key):
        self._keys[key_id] = key

    def retire(self, key_id):
        self._keys.pop(key_id, None)

    def verify(self, receipt, delivery_id, generation, code_hash, *, now):
        if not isinstance(receipt, dict):
            return False
        try:
            required = {"audience", "delivery_id", "generation", "code_hash",
                        "signed_at", "expires_at", "nonce", "key_id", "signature"}
            if set(receipt) != required or receipt["audience"] != "h01_activation":
                return False
            if (receipt["delivery_id"] != delivery_id or receipt["generation"] != generation
                    or receipt["code_hash"] != code_hash):
                return False
            issued, expiry = receipt["signed_at"], receipt["expires_at"]
            current = int(now.timestamp())
            if (type(issued) is not int or type(expiry) is not int or issued > current
                    or expiry <= current or expiry - issued > 60 or current - issued > 60):
                return False
            if not isinstance(receipt["nonce"], str) or len(receipt["nonce"]) != 32:
                return False
            key = self._keys.get(receipt["key_id"])
            if key is None or not isinstance(receipt["signature"], str):
                return False
            expected = hmac.new(key, _receipt_bytes(receipt), hashlib.sha256).hexdigest()
            return hmac.compare_digest(expected, receipt["signature"])
        except (TypeError, ValueError, KeyError):
            return False


def install_test_schema(database):
    source = Path(__file__).resolve().parents[1] / "candidate"
    filename = "h01_delivery_r28.pg.sql" if database.postgres else "h01_delivery_r28.sqlite.sql"
    script = (source / filename).read_text()
    with database.transaction() as conn:
        for statement in script.split(";"):
            if statement.strip():
                conn.execute(statement)


def _lock_account(conn, database, email):
    query = ("SELECT ac.actor_id,ac.email_verified_at,a.active,c.issued_at "
             "FROM accounts ac JOIN actors a ON a.id=ac.actor_id "
             "LEFT JOIN account_email_challenges c ON c.actor_id=ac.actor_id "
             "WHERE ac.email=?")
    if database.postgres:
        query += " FOR UPDATE OF ac"
    return conn.execute(query, (email,)).fetchone()


def _make_intent(conn, actor_id, email, envelope, purpose, now, ttl_seconds):
    if ttl_seconds <= 0:
        raise ValueError("invalid synthetic TTL")
    code = secrets.token_urlsafe(32)
    delivery_id = secrets.token_hex(16)
    generation = secrets.token_hex(16)
    expires_at = stamp(now + timedelta(seconds=ttl_seconds))
    conn.execute("INSERT INTO h01_delivery(delivery_id,actor_id,purpose,generation,"
                 "template_version,recipient_email,code_hash,ciphertext,key_id,"
                 "created_at,expires_at,state) VALUES (?,?,?,?,?,?,?,?,?,?,?,'queued')",
                 (delivery_id, actor_id, purpose, generation, "h01-test-v1", email,
                  hashlib.sha256(code.encode()).hexdigest(), envelope.encrypt(code),
                  envelope.key_id, stamp(now), expires_at))
    return delivery_id


def request_invite(database, email, envelope, *, now=None, read_level=1,
                   ttl_seconds=1800, after_intent_fault=False):
    email = normalize_email(email)
    now = now or datetime.now(timezone.utc)
    if read_level not in (1, 2, 3):
        raise ActivationRejected("invalid_read_level")
    actor_id = str(uuid4())
    unusable_password = hash_password(secrets.token_urlsafe(32))
    with database.transaction() as conn:
        if _lock_account(conn, database, email):
            raise ActivationRejected("email_already_exists")
        conn.execute("INSERT INTO actors(id,read_level) VALUES (?,?)", (actor_id, read_level))
        conn.execute("INSERT INTO accounts(actor_id,email,password_hash,created_at) "
                     "VALUES (?,?,?,?)", (actor_id, email, unusable_password, stamp(now)))
        delivery_id = _make_intent(conn, actor_id, email, envelope,
                                   "h01_invite", now, ttl_seconds)
        conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) "
                     "VALUES (?,?,?,?,?)", (actor_id, "auth.invite.intent", actor_id,
                                          "queued", stamp(now)))
        if after_intent_fault:
            raise RuntimeError("synthetic intent fault")
    return actor_id, delivery_id


def request_invite_authorized(database, email, envelope, *, session_cookie,
                              now=None, read_level=1, ttl_seconds=1800,
                              after_intent_fault=False):
    """Internal candidate: derive inviter from live cookie, lock authority and intent together.

    A future HTTP caller must apply the existing Origin and CSRF guards before entry.
    This function has no public route and the role is synthetic until PM assigns its issuer.
    """
    email = normalize_email(email)
    moment = now or datetime.now(timezone.utc)
    if read_level not in (1, 2, 3):
        raise ActivationRejected("invalid_read_level")
    if not session_cookie:
        raise ActivationRejected("invite_not_authorized")
    session_hash = hashlib.sha256(session_cookie.encode()).hexdigest()
    with database.transaction() as conn:
        query = ("SELECT a.id,a.active,a.auth_epoch,ac.email_verified_at,"
                 "s.revoked,s.auth_epoch AS session_epoch,s.expires_at "
                 "FROM sessions s JOIN actors a ON a.id=s.actor_id "
                 "JOIN accounts ac ON ac.actor_id=a.id WHERE s.session_hash=?")
        if database.postgres:
            query += " FOR UPDATE OF a,ac,s"
        inviter = conn.execute(query, (session_hash,)).fetchone()
        if not inviter or not inviter["active"] or inviter["revoked"] or not inviter["email_verified_at"]:
            raise ActivationRejected("invite_not_authorized")
        if inviter["auth_epoch"] != inviter["session_epoch"]:
            raise ActivationRejected("invite_not_authorized")
        try:
            expiry = datetime.fromisoformat(inviter["expires_at"].replace("Z", "+00:00"))
        except (AttributeError, ValueError):
            raise ActivationRejected("invite_not_authorized") from None
        if expiry.tzinfo is None or moment >= expiry:
            raise ActivationRejected("invite_not_authorized")
        role_query = ("SELECT expires_at FROM role_grants WHERE actor_id=? "
                      "AND role='account_inviter' AND domain_code='*'")
        if database.postgres:
            role_query += " FOR UPDATE"
        role = conn.execute(role_query, (inviter["id"],)).fetchone()
        if not role:
            raise ActivationRejected("invite_not_authorized")
        if role["expires_at"]:
            try:
                role_expiry = datetime.fromisoformat(role["expires_at"].replace("Z", "+00:00"))
            except ValueError:
                raise ActivationRejected("invite_not_authorized") from None
            if role_expiry.tzinfo is None or moment >= role_expiry:
                raise ActivationRejected("invite_not_authorized")
        if _lock_account(conn, database, email):
            raise ActivationRejected("email_already_exists")
        actor_id = str(uuid4())
        unusable_password = hash_password(secrets.token_urlsafe(32))
        conn.execute("INSERT INTO actors(id,read_level) VALUES (?,?)", (actor_id, read_level))
        conn.execute("INSERT INTO accounts(actor_id,email,password_hash,created_at) "
                     "VALUES (?,?,?,?)", (actor_id, email, unusable_password, stamp(moment)))
        delivery_id = _make_intent(conn, actor_id, email, envelope,
                                   "h01_invite", moment, ttl_seconds)
        conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) "
                     "VALUES (?,?,?,?,?)", (inviter["id"], "auth.invite.intent",
                                          actor_id, "queued", stamp(moment)))
        if after_intent_fault:
            raise RuntimeError("synthetic intent fault")
        return actor_id, delivery_id


def request_resend(database, email, envelope, *, now=None, ttl_seconds=1800):
    email = normalize_email(email)
    now = now or datetime.now(timezone.utc)
    with database.transaction() as conn:
        row = _lock_account(conn, database, email)
        if not row or row["email_verified_at"] or not row["active"]:
            return None
        pending = conn.execute("SELECT delivery_id FROM h01_delivery "
                               "WHERE actor_id=? AND state IN ('queued','leased')",
                               (row["actor_id"],)).fetchone()
        if pending:
            return pending["delivery_id"]
        if row["issued_at"]:
            issued = datetime.fromisoformat(row["issued_at"].replace("Z", "+00:00"))
            if now - issued < timedelta(seconds=60):
                return None
        delivery_id = _make_intent(conn, row["actor_id"], email, envelope,
                                   "h01_resend", now, ttl_seconds)
        conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) "
                     "VALUES (?,?,?,?,?)", (row["actor_id"], "auth.resend.intent",
                                          row["actor_id"], "queued", stamp(now)))
        return delivery_id


@dataclass(frozen=True)
class Claim:
    delivery_id: str
    worker_id: str
    token: int


def _delivery_for_update(conn, database, delivery_id):
    query = ("SELECT actor_id,purpose,code_hash,expires_at,state,claim_count,"
             "lease_owner,lease_token,lease_until,next_retry_at "
             "FROM h01_delivery WHERE delivery_id=?")
    if database.postgres:
        query += " FOR UPDATE"
    return conn.execute(query, (delivery_id,)).fetchone()


def claim(database, delivery_id, worker_id, *, now, lease_seconds=30, max_claims=3):
    if not worker_id or lease_seconds <= 0 or max_claims <= 0:
        raise ValueError("invalid synthetic lease policy")
    with database.transaction() as conn:
        row = _delivery_for_update(conn, database, delivery_id)
        if not row or row["state"] not in ("queued", "leased"):
            return "not_queued"
        if now >= datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00")):
            conn.execute("UPDATE h01_delivery SET state='expired',lease_owner=NULL,lease_until=NULL "
                         "WHERE delivery_id=?", (delivery_id,))
            return "expired"
        if row["state"] == "leased" and row["lease_until"]:
            lease_end = datetime.fromisoformat(row["lease_until"].replace("Z", "+00:00"))
            if now < lease_end:
                return "busy"
        if row["next_retry_at"]:
            retry_at = datetime.fromisoformat(row["next_retry_at"].replace("Z", "+00:00"))
            if now < retry_at:
                return "retry_wait"
        if row["claim_count"] >= max_claims:
            conn.execute("UPDATE h01_delivery SET state='failed',lease_owner=NULL,lease_until=NULL "
                         "WHERE delivery_id=?", (delivery_id,))
            return "attempts_exhausted"
        token = row["lease_token"] + 1
        conn.execute("UPDATE h01_delivery SET state='leased',lease_owner=?,lease_token=?,"
                     "lease_until=?,claim_count=claim_count+1 WHERE delivery_id=?",
                     (worker_id, token, stamp(now + timedelta(seconds=lease_seconds)), delivery_id))
        return Claim(delivery_id, worker_id, token)


def _current(row, ticket, now):
    return bool(row and row["state"] == "leased" and row["lease_owner"] == ticket.worker_id
                and row["lease_token"] == ticket.token and row["lease_until"]
                and now < datetime.fromisoformat(row["lease_until"].replace("Z", "+00:00")))


def release(database, ticket, *, now, retry_delay=0):
    with database.transaction() as conn:
        row = _delivery_for_update(conn, database, ticket.delivery_id)
        if not _current(row, ticket, now):
            return "stale_claim"
        conn.execute("UPDATE h01_delivery SET state='queued',lease_owner=NULL,lease_until=NULL,"
                     "next_retry_at=? WHERE delivery_id=?",
                     (stamp(now + timedelta(seconds=retry_delay)), ticket.delivery_id))
        return "retry"


def acknowledge(database, delivery_id, ticket, receipt_id, *, now,
                after_ack_fault=False):
    if not receipt_id:
        return "no_receipt"
    with database.transaction() as conn:
        row = _delivery_for_update(conn, database, delivery_id)
        if not row or not _current(row, ticket, now):
            return "stale_claim"
        if now >= datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00")):
            conn.execute("UPDATE h01_delivery SET state='expired',lease_owner=NULL,lease_until=NULL "
                         "WHERE delivery_id=?", (delivery_id,))
            return "expired"
        account = conn.execute("SELECT a.active,ac.email_verified_at FROM accounts ac "
                               "JOIN actors a ON a.id=ac.actor_id WHERE ac.actor_id=?",
                               (row["actor_id"],)).fetchone()
        if not account or not account["active"] or account["email_verified_at"]:
            return "not_eligible"
        conn.execute("INSERT INTO account_email_challenges"
                     "(actor_id,challenge_hash,issued_at,expires_at,consumed_at,attempts) "
                     "VALUES (?,?,?,?,NULL,0) ON CONFLICT(actor_id) DO UPDATE SET "
                     "challenge_hash=excluded.challenge_hash,issued_at=excluded.issued_at,"
                     "expires_at=excluded.expires_at,consumed_at=NULL,attempts=0",
                     (row["actor_id"], row["code_hash"], stamp(now), row["expires_at"]))
        conn.execute("UPDATE h01_delivery SET state='accepted',lease_owner=NULL,lease_until=NULL,"
                     "receipt_digest=? WHERE delivery_id=?",
                     (hashlib.sha256(receipt_id.encode()).hexdigest(), delivery_id))
        conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) "
                     "VALUES (?,?,?,?,?)", (row["actor_id"], "auth.delivery.accept",
                                          row["actor_id"], row["purpose"], stamp(now)))
        if after_ack_fault:
            raise RuntimeError("synthetic ack fault")
        return "accepted"


def cancel(database, delivery_id):
    with database.transaction() as conn:
        changed = conn.execute("UPDATE h01_delivery SET state='cancelled',lease_owner=NULL,"
                               "lease_until=NULL WHERE delivery_id=? AND state IN ('queued','leased')",
                               (delivery_id,)).rowcount
        return "cancelled" if changed else "not_queued"


def purge_expired_payloads(database, *, now):
    """Erase expired test payloads without touching the active 005 challenge."""
    with database.transaction() as conn:
        query = "SELECT delivery_id,expires_at,state,ciphertext FROM h01_delivery"
        if database.postgres:
            query += " FOR UPDATE"
        cleared = 0
        for row in conn.execute(query).fetchall():
            expires = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
            if expires > now or not row["ciphertext"]:
                continue
            state = ("expired" if row["state"] in ("queued", "leased")
                     else row["state"])
            conn.execute("UPDATE h01_delivery SET state=?,ciphertext=?,recipient_email='',"
                         "code_hash='',key_id='',lease_owner=NULL,lease_until=NULL "
                         "WHERE delivery_id=?", (state, b"", row["delivery_id"]))
            cleared += 1
        return cleared


def deliver(database, delivery_id, envelope, provider, *, now, worker_id,
            after_ack_fault=False, require_signed=False, receipt_verifier=None,
            retry_delay_seconds=0, clock=None):
    ticket = claim(database, delivery_id, worker_id, now=now, max_claims=5)
    if not isinstance(ticket, Claim):
        return ticket
    with database.connection() as conn:
        row = conn.execute("SELECT recipient_email,code_hash,ciphertext,key_id,generation FROM h01_delivery "
                           "WHERE delivery_id=?", (delivery_id,)).fetchone()
    if not row:
        release(database, ticket, now=clock() if clock else now,
                retry_delay=retry_delay_seconds)
        return "payload_unavailable"
    try:
        if hasattr(envelope, "decrypt_for"):
            code = envelope.decrypt_for(row["key_id"], row["ciphertext"])
        else:
            if row["key_id"] != envelope.key_id:
                raise KeyError("unavailable envelope key")
            code = envelope.decrypt(row["ciphertext"])
    except (KeyError, subprocess.CalledProcessError, UnicodeError):
        release(database, ticket, now=clock() if clock else now,
                retry_delay=retry_delay_seconds)
        return "payload_unavailable"
    if hashlib.sha256(code.encode()).hexdigest() != row["code_hash"]:
        release(database, ticket, now=clock() if clock else now,
                retry_delay=retry_delay_seconds)
        return "payload_unavailable"
    if require_signed and (receipt_verifier is None or not hasattr(provider, "send_signed")):
        release(database, ticket, now=clock() if clock else now,
                retry_delay=retry_delay_seconds)
        return "receipt_unavailable"
    try:
        if require_signed:
            receipt = provider.send_signed(delivery_id, row["recipient_email"], code,
                                           generation=row["generation"],
                                           code_hash=row["code_hash"], now=now)
        else:
            receipt = provider.send(delivery_id, row["recipient_email"], code)
    except (ProviderTimeout, ProviderFailure):
        release(database, ticket, now=clock() if clock else now,
                retry_delay=retry_delay_seconds)
        return "retry"
    finish_time = clock() if clock else now
    if require_signed:
        if not receipt_verifier.verify(receipt, delivery_id, row["generation"],
                                       row["code_hash"], now=finish_time):
            release(database, ticket, now=finish_time,
                    retry_delay=retry_delay_seconds)
            return "receipt_rejected"
        receipt = hashlib.sha256(_receipt_bytes(receipt) + receipt["signature"].encode()).hexdigest()
    return acknowledge(database, delivery_id, ticket, receipt, now=finish_time,
                       after_ack_fault=after_ack_fault)
