"""Controlled email invitations with a local capture sink; no outbound mail transport."""
import hashlib
import hmac
import json
import os
import secrets
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from .passwords import hash_password


class ActivationRejected(ValueError):
    pass


def utc_now():
    return datetime.now(timezone.utc)


def stamp(value):
    return value.isoformat().replace("+00:00", "Z")


def normalize_email(value):
    email = value.strip().casefold()
    if not email or email.count("@") != 1 or any(ch.isspace() for ch in email):
        raise ActivationRejected("invalid_email")
    return email


class CaptureMailSink:
    """Appends one JSON record per challenge to a private, local test file."""
    def __init__(self, path):
        self.path = Path(path)

    def capture(self, email, challenge, expires_at):
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(self.path, flags, 0o600)
        try:
            if stat.S_IMODE(os.fstat(fd).st_mode) & 0o077:
                raise ActivationRejected("capture_file_not_private")
            data = json.dumps({"email": email, "challenge": challenge,
                               "expires_at": expires_at}, ensure_ascii=False) + "\n"
            payload = memoryview(data.encode())
            while payload:
                payload = payload[os.write(fd, payload):]
        finally:
            os.close(fd)


def _issue(conn, actor_id, email, sink, moment):
    challenge = secrets.token_urlsafe(32)
    expires_at = stamp(moment + timedelta(minutes=30))
    conn.execute("INSERT INTO account_email_challenges"
                 "(actor_id,challenge_hash,issued_at,expires_at,consumed_at,attempts)"
                 " VALUES (?,?,?,?,NULL,0) ON CONFLICT(actor_id) DO UPDATE SET"
                 " challenge_hash=excluded.challenge_hash,issued_at=excluded.issued_at,"
                 " expires_at=excluded.expires_at,consumed_at=NULL,attempts=0",
                 (actor_id, hashlib.sha256(challenge.encode()).hexdigest(), stamp(moment), expires_at))
    sink.capture(email, challenge, expires_at)


def invite_account(database, email, sink, read_level=1):
    email = normalize_email(email)
    if read_level not in (1, 2, 3):
        raise ActivationRejected("invalid_read_level")
    actor_id = str(uuid4())
    unusable_password = hash_password(secrets.token_urlsafe(32))
    moment = utc_now()
    with database.transaction() as conn:
        if conn.execute("SELECT 1 FROM accounts WHERE email=?", (email,)).fetchone():
            raise ActivationRejected("email_already_exists")
        conn.execute("INSERT INTO actors(id,read_level) VALUES (?,?)", (actor_id, read_level))
        conn.execute("INSERT INTO accounts(actor_id,email,password_hash,created_at) VALUES (?,?,?,?)",
                     (actor_id, email, unusable_password, stamp(moment)))
        _issue(conn, actor_id, email, sink, moment)
        conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                     (actor_id, "auth.invite", actor_id, "pending_email", stamp(moment)))
    return actor_id


def resend_activation(database, email, sink):
    email = normalize_email(email)
    moment = utc_now()
    with database.transaction() as conn:
        row = conn.execute("SELECT ac.actor_id,ac.email_verified_at,a.active,c.issued_at"
                           " FROM accounts ac JOIN actors a ON a.id=ac.actor_id"
                           " LEFT JOIN account_email_challenges c ON c.actor_id=ac.actor_id"
                           " WHERE ac.email=?", (email,)).fetchone()
        if not row or row["email_verified_at"] or not row["active"]:
            return
        if row["issued_at"]:
            issued = datetime.fromisoformat(row["issued_at"].replace("Z", "+00:00"))
            if moment - issued < timedelta(seconds=60):
                return
        _issue(conn, row["actor_id"], email, sink, moment)
        conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                     (row["actor_id"], "auth.resend_activation", row["actor_id"], "issued", stamp(moment)))


def activate_account(database, email, challenge, password):
    email = normalize_email(email)
    if not challenge or len(challenge) > 256:
        raise ActivationRejected("challenge_invalid")
    moment = utc_now()
    accepted = False
    with database.transaction() as conn:
        row = conn.execute("SELECT ac.actor_id,ac.email_verified_at,a.active,c.challenge_hash,"
                           "c.expires_at,c.consumed_at,c.attempts FROM accounts ac"
                           " JOIN actors a ON a.id=ac.actor_id"
                           " LEFT JOIN account_email_challenges c ON c.actor_id=ac.actor_id"
                           " WHERE ac.email=?", (email,)).fetchone()
        if row and row["active"] and not row["email_verified_at"] and row["challenge_hash"] and not row["consumed_at"]:
            expires = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
            valid = (row["attempts"] < 5 and expires > moment and
                     hmac.compare_digest(row["challenge_hash"], hashlib.sha256(challenge.encode()).hexdigest()))
            if valid:
                conn.execute("UPDATE accounts SET password_hash=?,email_verified_at=? WHERE actor_id=?",
                             (hash_password(password), stamp(moment), row["actor_id"]))
                conn.execute("UPDATE account_email_challenges SET consumed_at=? WHERE actor_id=?",
                             (stamp(moment), row["actor_id"]))
                conn.execute("UPDATE actors SET auth_epoch=auth_epoch+1 WHERE id=?", (row["actor_id"],))
                conn.execute("UPDATE sessions SET revoked=1 WHERE actor_id=?", (row["actor_id"],))
                conn.execute("DELETE FROM login_failures WHERE email=?", (email,))
                conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                             (row["actor_id"], "auth.activate", row["actor_id"], "success", stamp(moment)))
                accepted = True
            elif row["attempts"] < 5:
                conn.execute("UPDATE account_email_challenges SET attempts=attempts+1 WHERE actor_id=?",
                             (row["actor_id"],))
    if not accepted:
        raise ActivationRejected("challenge_invalid")
