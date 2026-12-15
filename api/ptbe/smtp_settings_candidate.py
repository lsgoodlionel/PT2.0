"""Isolated E3 SMTP settings. Product registration and transport are closed by default."""

import hashlib
import json
import re
import smtplib
import ssl
import stat
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import parseaddr
from pathlib import Path
from uuid import uuid4


class SettingsRejected(ValueError):
    pass


class AcceptanceUnknown(RuntimeError):
    pass


PROFILES = {"163", "gmail", "hotmail"}
ALIAS = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}$")


def _address(value):
    if not isinstance(value, str) or not value or value != value.strip():
        raise SettingsRejected("address_invalid")
    if any(ord(char) < 33 or ord(char) > 126 for char in value):
        raise SettingsRejected("address_invalid")
    name, parsed = parseaddr(value)
    if name or parsed != value or value.count("@") != 1:
        raise SettingsRejected("address_invalid")
    local, domain = value.rsplit("@", 1)
    if (not local or not domain or domain.startswith(".") or domain.endswith(".")
            or ".." in domain or "." not in domain):
        raise SettingsRejected("address_invalid")
    return local + "@" + domain.lower()


def _private_file(path):
    if not path or not Path(path).is_absolute():
        return False
    try:
        info = Path(path).lstat()
    except OSError:
        return False
    try:
        Path(path).resolve().relative_to(Path(__file__).resolve().parents[2])
        return False  # References must live outside this checkout.
    except ValueError:
        pass
    return stat.S_ISREG(info.st_mode) and not (stat.S_IMODE(info.st_mode) & 0o077)


class ReferenceCatalog:
    """Trusted server-side aliases only. No path is accepted from an HTTP request."""

    def __init__(self, credentials=None, allowlists=None, authorizations=None):
        self.entries = {"credentials": credentials or {}, "allowlists": allowlists or {},
                        "authorizations": authorizations or {}}

    def options(self):
        return {kind: [{"id": alias, "label": alias} for alias in sorted(entries)]
                for kind, entries in self.entries.items()}

    def resolve(self, kind, alias):
        if not isinstance(alias, str) or not ALIAS.fullmatch(alias):
            raise SettingsRejected("reference_invalid")
        path = self.entries[kind].get(alias)
        if not _private_file(path):
            raise SettingsRejected("reference_unavailable")
        return str(path)


class ClosedTransport:
    def verify(self, sender, credential_file):
        raise SettingsRejected("transport_closed")

    def send_test(self, sender, credential_file, recipient):
        raise SettingsRejected("transport_closed")


class Smtp163Transport:
    """Explicit future injection only; never constructed by the default app."""

    @staticmethod
    def _close(smtp):
        # QUIT occurs after the decisive SMTP command. Its failure cannot revise
        # an already observed DATA acceptance or an explicit refusal.
        try:
            smtp.quit()
        except (OSError, smtplib.SMTPException):
            try:
                smtp.close()
            except (OSError, smtplib.SMTPException):
                pass

    @staticmethod
    def _open(sender, credential_file):
        if not _private_file(credential_file):
            raise SettingsRejected("reference_unavailable")
        try:
            password = Path(credential_file).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            raise SettingsRejected("reference_unavailable") from None
        if not password:
            raise SettingsRejected("reference_unavailable")
        context = ssl.create_default_context()
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        smtp = None
        try:
            smtp = smtplib.SMTP_SSL("smtp.163.com", 465, timeout=10, context=context)
            smtp.login(sender, password)
            return smtp
        except (OSError, smtplib.SMTPException) as exc:
            if smtp is not None:
                try:
                    smtp.close()
                except (OSError, smtplib.SMTPException):
                    pass
            if (isinstance(exc, smtplib.SMTPResponseException) and
                    500 <= exc.smtp_code < 600):
                raise SettingsRejected("smtp_rejected") from None
            raise AcceptanceUnknown("smtp_unconfirmed") from None

    def verify(self, sender, credential_file):
        smtp = self._open(sender, credential_file)
        try:
            return True
        finally:
            self._close(smtp)

    def send_test(self, sender, credential_file, recipient):
        message = EmailMessage()
        message["From"] = sender
        message["To"] = recipient
        message["Subject"] = "PT2.0 SMTP 测试"
        message.set_content("PT2.0 受控 SMTP 测试。服务器受理不代表收件箱送达。")
        smtp = self._open(sender, credential_file)
        try:
            try:
                refused = smtp.send_message(message, from_addr=sender, to_addrs=[recipient])
            except smtplib.SMTPRecipientsRefused:
                raise SettingsRejected("smtp_rejected") from None
            except smtplib.SMTPDataError as exc:
                if 500 <= exc.smtp_code < 600:
                    raise SettingsRejected("smtp_rejected") from None
                raise AcceptanceUnknown("smtp_unconfirmed") from None
            except (OSError, smtplib.SMTPException):
                raise AcceptanceUnknown("smtp_unconfirmed") from None
            if refused:
                raise SettingsRejected("smtp_rejected")
        finally:
            self._close(smtp)
        return True


def install_candidate_schema(database):
    """Explicit unnumbered installer for a disposable test database only."""
    with database.transaction() as conn:
        conn.execute("CREATE TABLE r29_smtp_settings (id INTEGER PRIMARY KEY CHECK(id=1),"
                     "revision INTEGER NOT NULL,enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),"
                     "profile TEXT NOT NULL,sender TEXT NOT NULL,credential_ref_id TEXT,"
                     "allowlist_ref_id TEXT,authorization_ref_id TEXT,"
                     "verified_revision INTEGER,verification_state TEXT NOT NULL,"
                     "last_test_state TEXT NOT NULL)")
        conn.execute("CREATE TABLE r29_smtp_actions (actor_id TEXT NOT NULL,action TEXT NOT NULL,"
                     "request_key TEXT NOT NULL,request_digest TEXT NOT NULL,response_json TEXT NOT NULL,"
                     "PRIMARY KEY(actor_id,action,request_key))")
        conn.execute("CREATE TABLE r29_smtp_audit (id TEXT PRIMARY KEY,actor_id TEXT NOT NULL,"
                     "action TEXT NOT NULL,revision INTEGER NOT NULL,result TEXT NOT NULL,"
                     "at TEXT NOT NULL)")
        conn.execute("INSERT INTO r29_smtp_settings VALUES (1,0,0,'163','',NULL,NULL,NULL,"
                     "NULL,'unverified','unverified')")


class SmtpSettingsService:
    def __init__(self, database, *, enabled=False, authority=None, references=None,
                 transport=None, max_verify_per_revision=3, max_tests_per_revision=3):
        self.database = database
        self.enabled = enabled
        self.authority = authority
        self.references = references or ReferenceCatalog()
        self.transport = transport or ClosedTransport()
        if max_verify_per_revision < 1 or max_tests_per_revision < 1:
            raise ValueError("SMTP action limits must be positive")
        self.max_verify_per_revision = max_verify_per_revision
        self.max_tests_per_revision = max_tests_per_revision

    def _guard(self, conn, actor_id):
        if not self.enabled:
            raise SettingsRejected("feature_disabled")
        if not self.authority or not self.authority.may_manage_mail(conn, actor_id):
            raise SettingsRejected("admin_forbidden")

    def _row(self, conn, *, lock=False):
        suffix = " FOR UPDATE" if lock and self.database.postgres else ""
        row = conn.execute("SELECT id,revision,enabled,profile,sender,credential_ref_id,"
                           "allowlist_ref_id,authorization_ref_id,verified_revision,"
                           "verification_state,last_test_state FROM r29_smtp_settings WHERE id=1" + suffix
                           ).fetchone()
        if not row:
            raise SettingsRejected("settings_unavailable")
        return row

    def _audit(self, conn, actor_id, action, revision, result):
        conn.execute("INSERT INTO r29_smtp_audit VALUES (?,?,?,?,?,?)",
                     (str(uuid4()), actor_id, action, revision, result,
                      datetime.now(timezone.utc).isoformat()))

    @staticmethod
    def _digest(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")
                              ).encode()).hexdigest()

    def _prior(self, conn, actor_id, action, key, payload):
        if not isinstance(key, str) or not 1 <= len(key) <= 200:
            raise SettingsRejected("idempotency_invalid")
        digest = self._digest(payload)
        row = conn.execute("SELECT request_digest,response_json FROM r29_smtp_actions "
                           "WHERE actor_id=? AND action=? AND request_key=?",
                           (actor_id, action, key)).fetchone()
        if row:
            if row["request_digest"] != digest:
                raise SettingsRejected("idempotency_conflict")
            return json.loads(row["response_json"]), digest
        return None, digest

    def _save(self, conn, actor_id, action, key, digest, response):
        conn.execute("INSERT INTO r29_smtp_actions VALUES (?,?,?,?,?)",
                     (actor_id, action, key, digest, json.dumps(response, sort_keys=True)))

    @staticmethod
    def _limit(conn, action, revision, maximum):
        count = conn.execute("SELECT count(*) AS n FROM r29_smtp_audit WHERE action=? "
                             "AND revision=?", (action, revision)).fetchone()["n"]
        if count >= maximum:
            raise SettingsRejected("action_limit_exceeded")

    def _view(self, row):
        return {"revision": row["revision"], "enabled": bool(row["enabled"]),
                "profile": row["profile"], "sender": row["sender"],
                "credential_ref_present": bool(row["credential_ref_id"]),
                "allowlist_ref_present": bool(row["allowlist_ref_id"]),
                "authorization_ref_present": bool(row["authorization_ref_id"]),
                "verification_state": row["verification_state"],
                "last_test_state": row["last_test_state"],
                "reference_options": self.references.options()}

    def get(self, actor_id):
        with self.database.connection() as conn:
            self._guard(conn, actor_id)
            row = self._row(conn)
        return self._view(row)

    def put(self, actor_id, *, expected_revision, enabled, profile, sender,
            credential_ref_id, allowlist_ref_id, authorization_ref_id, key):
        if profile not in PROFILES:
            raise SettingsRejected("profile_invalid")
        sender = _address(sender)
        expected_domains = {"163": ("163.com",), "gmail": ("gmail.com",),
                            "hotmail": ("hotmail.com", "outlook.com")}
        if sender.rsplit("@", 1)[1].lower() not in expected_domains[profile]:
            raise SettingsRejected("sender_profile_mismatch")
        payload = [expected_revision, enabled, profile, sender, credential_ref_id,
                   allowlist_ref_id, authorization_ref_id]
        with self.database.transaction() as conn:
            self._guard(conn, actor_id)
            row = self._row(conn, lock=True)
            prior, digest = self._prior(conn, actor_id, "save", key, payload)
            if prior:
                return prior
            if row["revision"] != expected_revision:
                raise SettingsRejected("revision_conflict")
            refs = []
            for kind, incoming, column in (
                ("credentials", credential_ref_id, "credential_ref_id"),
                ("allowlists", allowlist_ref_id, "allowlist_ref_id"),
                ("authorizations", authorization_ref_id, "authorization_ref_id"),
            ):
                alias = incoming if incoming is not None else row[column]
                if alias and (enabled or incoming is not None):
                    self.references.resolve(kind, alias)
                elif enabled:
                    raise SettingsRejected("reference_unavailable")
                refs.append(alias)
            revision = expected_revision + 1
            conn.execute("UPDATE r29_smtp_settings SET revision=?,enabled=?,profile=?,sender=?,"
                         "credential_ref_id=?,allowlist_ref_id=?,authorization_ref_id=?,"
                         "verified_revision=NULL,verification_state='unverified',"
                         "last_test_state='unverified' WHERE id=1",
                         (revision, int(enabled), profile, sender, *refs))
            response = self._view(self._row(conn))
            self._audit(conn, actor_id, "smtp.settings.save", revision, "saved")
            self._save(conn, actor_id, "save", key, digest, response)
            return response

    def _configured(self, row):
        if not row["enabled"] or row["profile"] != "163":
            raise SettingsRejected("profile_unavailable")
        sender = _address(row["sender"])
        if not sender.lower().endswith("@163.com"):
            raise SettingsRejected("sender_profile_mismatch")
        credential = self.references.resolve("credentials", row["credential_ref_id"])
        allowlist = self.references.resolve("allowlists", row["allowlist_ref_id"])
        self.references.resolve("authorizations", row["authorization_ref_id"])
        return sender, credential, allowlist

    def _recipient(self, address, allowlist_path):
        recipient = _address(address)
        try:
            allowed = json.loads(Path(allowlist_path).read_text(encoding="utf-8"))
            if (not isinstance(allowed, list) or not allowed or
                    len(set(allowed)) != len(allowed) or
                    any(_address(item) != item for item in allowed)):
                raise ValueError
        except (OSError, UnicodeError, ValueError, TypeError):
            raise SettingsRejected("allowlist_unavailable") from None
        if recipient not in allowed:
            raise SettingsRejected("recipient_forbidden")
        return recipient

    def verify(self, actor_id, *, expected_revision, key):
        with self.database.transaction() as conn:
            self._guard(conn, actor_id)
            row = self._row(conn, lock=True)
            if row["revision"] != expected_revision:
                raise SettingsRejected("revision_conflict")
            prior, digest = self._prior(conn, actor_id, "verify", key, [expected_revision])
            if prior:
                return prior
            self._limit(conn, "smtp.settings.verify", expected_revision,
                        self.max_verify_per_revision)
            sender, credential, _ = self._configured(row)
            try:
                self.transport.verify(sender, credential)
                state = "verified"
            except SettingsRejected as exc:
                if str(exc) == "transport_closed":
                    raise
                state = "rejected"
            except AcceptanceUnknown:
                state = "acceptance_unknown"
            conn.execute("UPDATE r29_smtp_settings SET verified_revision=?,verification_state=? "
                         "WHERE id=1", (expected_revision if state == "verified" else None, state))
            response = {"revision": expected_revision, "state": state,
                        "verification_state": state,
                        "synthetic": not isinstance(self.transport, Smtp163Transport),
                        "message": {"verified": "SMTP 身份验证通过", "rejected": "SMTP 身份验证遭拒绝",
                                    "acceptance_unknown": "SMTP 身份验证未确认"}[state]}
            self._audit(conn, actor_id, "smtp.settings.verify", expected_revision, state)
            self._save(conn, actor_id, "verify", key, digest, response)
            return response

    def test_send(self, actor_id, *, expected_revision, recipient, key):
        with self.database.transaction() as conn:
            self._guard(conn, actor_id)
            row = self._row(conn, lock=True)
            if row["revision"] != expected_revision:
                raise SettingsRejected("revision_conflict")
            prior, digest = self._prior(conn, actor_id, "test", key,
                                        [expected_revision, self._digest(recipient)])
            if prior:
                return prior
            self._limit(conn, "smtp.settings.test", expected_revision,
                        self.max_tests_per_revision)
            sender, credential, allowlist = self._configured(row)
            if row["verified_revision"] != expected_revision:
                raise SettingsRejected("verification_required")
            target = self._recipient(recipient, allowlist)
            try:
                self.transport.send_test(sender, credential, target)
                state = "smtp_accepted"
            except SettingsRejected as exc:
                if str(exc) == "transport_closed":
                    raise
                state = "rejected"
            except AcceptanceUnknown:
                state = "acceptance_unknown"
            conn.execute("UPDATE r29_smtp_settings SET last_test_state=? WHERE id=1", (state,))
            response = {"revision": expected_revision, "state": state,
                        "synthetic": not isinstance(self.transport, Smtp163Transport),
                        "message": {"smtp_accepted": "SMTP 服务器已受理；不代表送达",
                                    "rejected": "SMTP 服务器已拒绝",
                                    "acceptance_unknown": "SMTP 受理状态未确认"}[state],
                        "delivered_to_inbox": False}
            self._audit(conn, actor_id, "smtp.settings.test", expected_revision, state)
            self._save(conn, actor_id, "test", key, digest, response)
            return response
