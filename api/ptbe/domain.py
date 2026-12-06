import hashlib
import json
from datetime import datetime, timezone
from uuid import uuid4


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def new_id():
    return str(uuid4())


def content_hash(title: str, body: str):
    payload = json.dumps({"title": title, "body": body}, ensure_ascii=False,
                         sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def valid_until(expires_at):
    if expires_at is None:
        return True
    try:
        expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
        if expiry.tzinfo is None:
            return False
        return expiry > datetime.now(timezone.utc)
    except ValueError:
        return False


def has_role(conn, actor_id: str, role: str, domain_code: str):
    row = conn.execute("SELECT expires_at FROM role_grants WHERE actor_id=? AND role=? AND domain_code=?",
                       (actor_id, role, domain_code)).fetchone()
    return bool(row and valid_until(row["expires_at"]))


def can_read(conn, actor, concept):
    if not actor or not actor["active"] or concept["status"] != "published":
        return False
    return can_read_level(conn, actor, concept["required_level"], concept["domain_code"])


def can_read_level(conn, actor, required_level, domain_code):
    if not actor or not actor["active"]:
        return False
    if required_level <= 1:
        return True
    qualification = conn.execute(
        "SELECT level, expires_at FROM qualifications WHERE actor_id=? AND domain_code=?",
        (actor["id"], domain_code)).fetchone()
    return bool(qualification and valid_until(qualification["expires_at"])
                and actor["read_level"] >= required_level
                and qualification["level"] >= required_level)
