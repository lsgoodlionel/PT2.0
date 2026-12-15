"""Explicit no-network E3 same-origin preview. Never use as a product entrypoint."""

import json
import os
import stat
from datetime import datetime, timezone
from pathlib import Path

from fastapi.staticfiles import StaticFiles

from ptbe.app import create_app
from ptbe.smtp_settings_candidate import (ReferenceCatalog, SettingsRejected,
                                          Smtp163Transport, SmtpSettingsService, _address)


class SyntheticMailAuthority:
    def may_manage_mail(self, conn, actor_id):
        row = conn.execute("SELECT a.active,ac.email_verified_at,g.expires_at FROM actors a "
                           "JOIN accounts ac ON ac.actor_id=a.id JOIN role_grants g ON g.actor_id=a.id "
                           "WHERE a.id=? AND g.role='mail_admin' AND g.domain_code='*'",
                           (actor_id,)).fetchone()
        if not row or not row["active"] or not row["email_verified_at"]:
            return False
        try:
            expiry = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
            return expiry.tzinfo is not None and expiry > datetime.now(timezone.utc)
        except (ValueError, AttributeError):
            return False


class SyntheticSmtp:
    def verify(self, sender, credential_file):
        return True

    def send_test(self, sender, credential_file, recipient):
        return True


class ControlledSmtp163(Smtp163Transport):
    """C1-only real transport; every call rechecks an external named approval."""

    def __init__(self, approval_file):
        self.approval_file = approval_file

    def _approved(self, sender, recipient=None):
        try:
            data = _private_json(self.approval_file)
        except (OSError, UnicodeError, ValueError, RuntimeError):
            raise SettingsRejected("live_approval_missing") from None
        try:
            expiry = datetime.fromisoformat(data["expires_at"].replace("Z", "+00:00"))
            approved = (data["profile"] == "163" and
                        _address(data["sender"]) == sender and
                        isinstance(data["approved_by"], str) and
                        bool(data["approved_by"].strip()) and
                        expiry.tzinfo is not None and expiry > datetime.now(timezone.utc))
            if recipient is not None:
                approved = approved and _address(data["recipient"]) == recipient
        except (KeyError, ValueError, TypeError, AttributeError, SettingsRejected):
            approved = False
        if not approved:
            raise SettingsRejected("live_approval_missing")

    def verify(self, sender, credential_file):
        self._approved(sender)
        return super().verify(sender, credential_file)

    def send_test(self, sender, credential_file, recipient):
        self._approved(sender, recipient)
        return super().send_test(sender, credential_file, recipient)


def _private_json(path):
    candidate = Path(path)
    if not candidate.is_absolute() or candidate.is_symlink():
        raise RuntimeError("E3 private catalog unavailable")
    try:
        candidate.resolve().relative_to(Path(__file__).resolve().parents[1])
        raise RuntimeError("E3 private catalog unavailable")
    except ValueError:
        pass
    info = candidate.stat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
        raise RuntimeError("E3 private catalog unavailable")
    return json.loads(candidate.read_text(encoding="utf-8"))


def create_preview_app():
    if (os.environ.get("APP_ENV", "").lower() not in ("test", "development") or
            os.environ.get("PTBE_SMTP_SETTINGS_CANDIDATE") != "1" or
            os.environ.get("E3_PREVIEW_ENABLED") != "1"):
        raise RuntimeError("E3 preview closed")
    mode = os.environ.get("E3_TRANSPORT", "synthetic")
    if mode == "synthetic" and os.environ.get("E3_SYNTHETIC_ONLY") == "1":
        transport = SyntheticSmtp()
    elif (mode == "smtp163" and os.environ.get("E3_LIVE_SEND_APPROVED") == "1" and
          os.environ.get("E3_LIVE_APPROVAL_FILE")):
        transport = ControlledSmtp163(os.environ["E3_LIVE_APPROVAL_FILE"])
    else:
        raise RuntimeError("E3 transport closed")
    db_path = os.environ.get("E3_DB_PATH", "")
    catalog_path = os.environ.get("E3_CATALOG_FILE", "")
    if not db_path or not Path(db_path).is_absolute() or not catalog_path:
        raise RuntimeError("E3 preview inputs missing")
    catalog = _private_json(catalog_path)
    refs = ReferenceCatalog(credentials=catalog.get("credentials"),
                            allowlists=catalog.get("allowlists"),
                            authorizations=catalog.get("authorizations"))
    def factory(database):
        return SmtpSettingsService(database, enabled=True,
                                   authority=SyntheticMailAuthority(),
                                   references=refs, transport=transport)
    app = create_app(database_path=db_path, smtp_settings_factory=factory)
    dist = Path(__file__).resolve().parents[1] / "web/e3-mail-settings/dist-real"
    if not (dist / "index.html").is_file():
        raise RuntimeError("E3 frontend assets missing")
    app.mount("/admin/mail-settings", StaticFiles(directory=str(dist), html=True),
              name="r29-e3-mail-settings")
    return app
