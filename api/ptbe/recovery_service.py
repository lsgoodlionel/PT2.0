"""Isolated account recovery service candidate; no product route or mail send."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets

from ptbe.email_activation import ActivationRejected, normalize_email
from ptbe.passwords import hash_password


class RecoveryRejected(ValueError):
    pass


@dataclass(frozen=True)
class RecoveryPolicy:
    ttl_seconds: int = 1800
    resend_cooldown_seconds: int = 60
    max_attempts: int = 5


def _moment(value):
    return value or datetime.now(timezone.utc)


def _stamp(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise RecoveryRejected("invalid_state")
    return parsed.astimezone(timezone.utc)


def request_recovery(database, email, capture_sink, *, moment=None,
                     policy=RecoveryPolicy()):
    """Return the same accepted body for every well-formed account state.

    If local capture fails, the transaction rolls back and the previous token
    stays usable. The caller owns global transport readiness and rate limits.
    """
    canonical = normalize_email(email)
    current = _moment(moment)
    try:
        with database.transaction() as conn:
            query = ("SELECT ac.actor_id,ac.email_verified_at,a.active,"
                     "c.issued_at FROM accounts ac JOIN actors a ON a.id=ac.actor_id "
                     "LEFT JOIN account_recovery_challenges c ON c.actor_id=ac.actor_id "
                     "WHERE ac.email=?")
            if database.postgres:
                query += " FOR UPDATE OF ac"
            row = conn.execute(query, (canonical,)).fetchone()
            if not row or not row["active"] or not row["email_verified_at"]:
                return {"accepted": True}
            if (row["issued_at"] and
                    current - _parse(row["issued_at"]) <
                    timedelta(seconds=policy.resend_cooldown_seconds)):
                return {"accepted": True}
            challenge = secrets.token_urlsafe(32)
            expires_at = _stamp(current + timedelta(seconds=policy.ttl_seconds))
            generation = secrets.token_hex(16)
            # This is only a local capture. Failure happens before the new row
            # is committed, so the existing hash remains valid.
            capture_sink.capture(canonical, challenge, expires_at)
            conn.execute("INSERT INTO account_recovery_challenges "
                         "(actor_id,challenge_hash,issued_at,expires_at,consumed_at,attempts,request_generation) "
                         "VALUES (?,?,?,?,NULL,0,?) ON CONFLICT(actor_id) DO UPDATE SET "
                         "challenge_hash=excluded.challenge_hash,issued_at=excluded.issued_at,"
                         "expires_at=excluded.expires_at,consumed_at=NULL,attempts=0,"
                         "request_generation=excluded.request_generation",
                         (row["actor_id"], hashlib.sha256(challenge.encode()).hexdigest(),
                          _stamp(current), expires_at, generation))
    except (OSError, ActivationRejected):
        # The HTTP adapter returns the same 202 and records only an internal
        # transport alert; no recipient-specific failure leaves this service.
        pass
    return {"accepted": True}


def complete_recovery(database, email, challenge, new_password, *, moment=None,
                      policy=RecoveryPolicy(), fault_hook=None, revocation_ledger=None):
    """Consume one challenge and atomically revoke every existing session."""
    canonical = normalize_email(email)
    if not challenge or len(challenge) > 256:
        raise RecoveryRejected("invalid")
    # Run the same password policy and work before account lookup. The HTTP
    # adapter maps policy errors independently of account existence.
    encoded = hash_password(new_password)
    supplied_hash = hashlib.sha256(challenge.encode()).hexdigest()
    current = _moment(moment)
    invalid = False
    with database.transaction() as conn:
        query = ("SELECT ac.actor_id,ac.email_verified_at,a.active,c.challenge_hash,"
                 "c.expires_at,c.consumed_at,c.attempts,c.request_generation "
                 "FROM accounts ac JOIN actors a ON a.id=ac.actor_id "
                 "LEFT JOIN account_recovery_challenges c ON c.actor_id=ac.actor_id "
                 "WHERE ac.email=?")
        if database.postgres:
            query += " FOR UPDATE OF ac"
        row = conn.execute(query, (canonical,)).fetchone()
        real_hash = row["challenge_hash"] if row and row["challenge_hash"] else "0" * 64
        matched = hmac.compare_digest(real_hash, supplied_hash)
        eligible = bool(row and row["active"] and row["email_verified_at"] and
                        row["challenge_hash"] and not row["consumed_at"] and
                        row["attempts"] < policy.max_attempts and
                        _parse(row["expires_at"]) > current)
        if not eligible or not matched:
            if (row and row["challenge_hash"] and not row["consumed_at"] and
                    row["attempts"] < policy.max_attempts):
                conn.execute("UPDATE account_recovery_challenges SET attempts=attempts+1 "
                             "WHERE actor_id=?", (row["actor_id"],))
            invalid = True
        else:
            if revocation_ledger is not None:
                revocation_ledger.revoke_actor(row["actor_id"])
            changed = conn.execute("UPDATE account_recovery_challenges SET consumed_at=? "
                                   "WHERE actor_id=? AND consumed_at IS NULL AND "
                                   "request_generation=?",
                                   (_stamp(current), row["actor_id"],
                                    row["request_generation"]))
            if changed.rowcount != 1:
                raise RecoveryRejected("invalid")
            conn.execute("UPDATE accounts SET password_hash=? WHERE actor_id=?",
                         (encoded, row["actor_id"]))
            conn.execute("UPDATE actors SET auth_epoch=auth_epoch+1 WHERE id=?",
                         (row["actor_id"],))
            conn.execute("UPDATE sessions SET revoked=1 WHERE actor_id=?",
                         (row["actor_id"],))
            conn.execute("DELETE FROM login_failures WHERE email=?", (canonical,))
            conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) "
                         "VALUES (?,?,?,?,?)", (row["actor_id"], "auth.recover",
                                              row["actor_id"], "success", _stamp(current)))
            if fault_hook is not None:
                fault_hook()
    if invalid:
        raise RecoveryRejected("invalid")
    return {"recovered": True, "requires_login": True}
