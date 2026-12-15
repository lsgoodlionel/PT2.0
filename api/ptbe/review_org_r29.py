"""Isolated D1/D4 review organization candidate. Never publishes knowledge."""

import hashlib
import json
from datetime import datetime, timezone
from uuid import uuid4


class OrgRejected(ValueError):
    pass


class DenyAuthority:
    """Default external authority adapter: no issuer is trusted."""

    def may_manage(self, actor_id, action, domain):
        return False


def _stamp():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _active(expiry):
    if not expiry:
        return False
    try:
        value = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
        return value.tzinfo is not None and value > datetime.now(timezone.utc)
    except ValueError:
        return False


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def install_candidate_schema(database):
    """Explicit, unnumbered test-only schema; never called by product startup."""
    with database.transaction() as conn:
        conn.execute("CREATE TABLE r29_org_grants (actor_id TEXT NOT NULL REFERENCES actors(id),"
                     "kind TEXT NOT NULL CHECK(kind IN ('qualification','professional','admin')) ,"
                     "domain_code TEXT NOT NULL, level INTEGER NOT NULL DEFAULT 0,"
                     "expires_at TEXT NOT NULL, revoked_at TEXT, revision INTEGER NOT NULL,"
                     "PRIMARY KEY(actor_id,kind,domain_code))")
        conn.execute("CREATE TABLE r29_org_events (id TEXT PRIMARY KEY, actor_id TEXT NOT NULL,"
                     "issuer_id TEXT NOT NULL, kind TEXT NOT NULL, domain_code TEXT NOT NULL,"
                     "action TEXT NOT NULL, revision INTEGER NOT NULL, at TEXT NOT NULL)")
        conn.execute("CREATE TABLE r29_review_cases (id TEXT PRIMARY KEY, author_id TEXT NOT NULL,"
                     "domain_code TEXT NOT NULL, digest_sha256 TEXT NOT NULL,"
                     "state TEXT NOT NULL, revision INTEGER NOT NULL)")
        conn.execute("CREATE TABLE r29_review_decisions (id TEXT PRIMARY KEY, case_id TEXT NOT NULL "
                     "REFERENCES r29_review_cases(id), stage TEXT NOT NULL, actor_id TEXT NOT NULL,"
                     "verdict TEXT NOT NULL, reason TEXT NOT NULL, digest_sha256 TEXT NOT NULL,"
                     "at TEXT NOT NULL, UNIQUE(case_id,stage))")
        conn.execute("CREATE TABLE r29_org_idempotency (actor_id TEXT NOT NULL, action TEXT NOT NULL,"
                     "request_key TEXT NOT NULL, request_digest TEXT NOT NULL, response_json TEXT NOT NULL,"
                     "PRIMARY KEY(actor_id,action,request_key))")


class ReviewOrgService:
    def __init__(self, database, *, enabled=False, authority=None):
        self.database = database
        self.enabled = enabled
        self.authority = authority or DenyAuthority()

    def _ready(self):
        if not self.enabled:
            raise OrgRejected("feature_disabled")

    def _actor(self, conn, actor_id):
        row = conn.execute("SELECT active FROM actors WHERE id=?", (actor_id,)).fetchone()
        if not row or not row["active"]:
            raise OrgRejected("actor_inactive")

    def _audit(self, conn, actor_id, action, target, result):
        conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                     (actor_id, action, target, result, _stamp()))

    def _idempotent(self, conn, actor, action, key, payload):
        if not key or len(key) > 200:
            raise OrgRejected("idempotency_key_invalid")
        digest = _digest(payload)
        row = conn.execute("SELECT request_digest,response_json FROM r29_org_idempotency "
                           "WHERE actor_id=? AND action=? AND request_key=?",
                           (actor, action, key)).fetchone()
        if row:
            if row["request_digest"] != digest:
                raise OrgRejected("idempotency_conflict")
            return json.loads(row["response_json"]), digest
        return None, digest

    def _save_idempotency(self, conn, actor, action, key, digest, response):
        conn.execute("INSERT INTO r29_org_idempotency VALUES (?,?,?,?,?)",
                     (actor, action, key, digest, json.dumps(response, sort_keys=True)))

    def _grant(self, conn, actor_id, kind, domain):
        return conn.execute("SELECT level,expires_at,revoked_at,revision FROM r29_org_grants "
                            "WHERE actor_id=? AND kind=? AND domain_code=?",
                            (actor_id, kind, domain)).fetchone()

    def _eligible(self, conn, actor_id, kind, domain):
        self._actor(conn, actor_id)
        row = self._grant(conn, actor_id, kind, domain)
        return bool(row and not row["revoked_at"] and _active(row["expires_at"]))

    def change_grant(self, issuer_id, actor_id, kind, domain, *, level, expires_at,
                     revoke=False, expected_revision=0, idempotency_key):
        self._ready()
        if kind not in ("qualification", "professional", "admin") or not domain or (
                kind == "admin" and domain != "*") or (kind != "admin" and domain == "*"):
            raise OrgRejected("scope_invalid")
        if issuer_id == actor_id:
            raise OrgRejected("issuer_ineligible")
        if not revoke and (not _active(expires_at) or
                           (kind == "qualification" and level not in (1, 2, 3)) or
                           (kind != "qualification" and level != 0)):
            raise OrgRejected("grant_invalid")
        payload = [actor_id, kind, domain, level, expires_at, revoke, expected_revision]
        with self.database.transaction() as conn:
            self._actor(conn, issuer_id)
            self._actor(conn, actor_id)
            if not self.authority.may_manage(issuer_id, kind, domain):
                raise OrgRejected("issuer_ineligible")
            prior, digest = self._idempotent(conn, issuer_id, "org.grant", idempotency_key, payload)
            if prior:
                return prior
            old = self._grant(conn, actor_id, kind, domain)
            current = old["revision"] if old else 0
            if current != expected_revision or (revoke and not old):
                raise OrgRejected("grant_revision_conflict")
            revision = current + 1
            at = _stamp()
            conn.execute("INSERT INTO r29_org_grants VALUES (?,?,?,?,?,?,?) ON CONFLICT"
                         "(actor_id,kind,domain_code) DO UPDATE SET level=excluded.level,"
                         "expires_at=excluded.expires_at,revoked_at=excluded.revoked_at,"
                         "revision=excluded.revision",
                         (actor_id, kind, domain, level, expires_at or at,
                          at if revoke else None, revision))
            conn.execute("INSERT INTO r29_org_events VALUES (?,?,?,?,?,?,?,?)",
                         (str(uuid4()), actor_id, issuer_id, kind, domain,
                          "revoke" if revoke else "grant", revision, at))
            result = {"actor_id": actor_id, "kind": kind, "domain_code": domain,
                      "revision": revision, "active": not revoke}
            self._audit(conn, issuer_id, "org.grant.revoke" if revoke else "org.grant.issue",
                        actor_id, kind)
            self._save_idempotency(conn, issuer_id, "org.grant", idempotency_key, digest, result)
            return result

    def create_case(self, author_id, case_id, domain, digest_sha256):
        self._ready()
        if not domain or len(digest_sha256) != 64 or any(c not in "0123456789abcdef" for c in digest_sha256):
            raise OrgRejected("case_invalid")
        with self.database.transaction() as conn:
            self._actor(conn, author_id)
            if conn.execute("SELECT 1 FROM r29_review_cases WHERE id=?", (case_id,)).fetchone():
                raise OrgRejected("case_conflict")
            conn.execute("INSERT INTO r29_review_cases VALUES (?,?,?,?,?,1)",
                         (case_id, author_id, domain, digest_sha256, "pending_professional"))
            self._audit(conn, author_id, "org.case.create", case_id, "pending_professional")
            return {"case_id": case_id, "state": "pending_professional", "revision": 1}

    def decide(self, actor_id, case_id, stage, verdict, reason, expected_digest,
               expected_revision, *, conflict_declaration, idempotency_key):
        self._ready()
        if stage not in ("professional", "admin") or verdict not in ("approve", "reject") or (
                not reason.strip() or conflict_declaration != "none"):
            raise OrgRejected("decision_invalid")
        payload = [case_id, stage, verdict, reason, expected_digest, expected_revision,
                   conflict_declaration]
        with self.database.transaction() as conn:
            self._actor(conn, actor_id)
            prior, digest = self._idempotent(conn, actor_id, "org.decision", idempotency_key, payload)
            if prior:
                return prior
            case = conn.execute("SELECT * FROM r29_review_cases WHERE id=?", (case_id,)).fetchone()
            if not case:
                raise OrgRejected("case_missing")
            if case["digest_sha256"] != expected_digest or case["revision"] != expected_revision:
                raise OrgRejected("case_revision_conflict")
            if actor_id == case["author_id"]:
                raise OrgRejected("self_review")
            if stage == "professional":
                if case["state"] != "pending_professional" or not self._eligible(
                        conn, actor_id, "professional", case["domain_code"]):
                    raise OrgRejected("reviewer_ineligible")
                qualification = self._grant(conn, actor_id, "qualification", case["domain_code"])
                if not qualification or qualification["level"] < 3 or not self._eligible(
                        conn, actor_id, "qualification", case["domain_code"]):
                    raise OrgRejected("qualification_missing")
            else:
                professional = conn.execute("SELECT actor_id,verdict FROM r29_review_decisions "
                                            "WHERE case_id=? AND stage='professional'",
                                            (case_id,)).fetchone()
                professional_qualification = (self._grant(conn, professional["actor_id"],
                                                         "qualification", case["domain_code"])
                                              if professional else None)
                if (case["state"] != "pending_admin" or not professional or
                        professional["verdict"] != "approve" or
                        actor_id == professional["actor_id"] or
                        not self._eligible(conn, professional["actor_id"], "professional",
                                           case["domain_code"]) or
                        not professional_qualification or professional_qualification["level"] < 3 or
                        not self._eligible(conn, professional["actor_id"], "qualification",
                                           case["domain_code"]) or
                        not self._eligible(conn, actor_id, "admin", "*")):
                    raise OrgRejected("admin_ineligible")
            conn.execute("INSERT INTO r29_review_decisions VALUES (?,?,?,?,?,?,?,?)",
                         (str(uuid4()), case_id, stage, actor_id, verdict, reason,
                          expected_digest, _stamp()))
            new_state = "rejected" if verdict == "reject" else (
                "pending_admin" if stage == "professional" else "approved_internal")
            conn.execute("UPDATE r29_review_cases SET state=?,revision=revision+1 WHERE id=?",
                         (new_state, case_id))
            result = {"case_id": case_id, "state": new_state, "revision": expected_revision + 1,
                      "publications": 0}
            self._audit(conn, actor_id, "org.review." + stage, case_id, verdict)
            self._save_idempotency(conn, actor_id, "org.decision", idempotency_key, digest, result)
            return result
