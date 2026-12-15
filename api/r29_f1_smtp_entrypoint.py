"""Disposable F1 SMTP admin integration. No real SMTP transport is reachable."""

import os

from ptbe.app import create_app
from ptbe.smtp_settings_candidate import ReferenceCatalog, SmtpSettingsService
from api.r29_e3_preview import SyntheticMailAuthority, SyntheticSmtp, _private_json


def create_f1_app():
    if (os.environ.get("APP_ENV") != "test" or
            os.environ.get("PTBE_SMTP_SETTINGS_CANDIDATE") != "1" or
            os.environ.get("E3_SYNTHETIC_ONLY") != "1" or
            os.environ.get("E3_TRANSPORT") != "synthetic" or
            os.environ.get("E3_LIVE_SEND_APPROVED")):
        raise RuntimeError("F1 synthetic SMTP integration closed")
    catalog = _private_json(os.environ["E3_CATALOG_FILE"])
    references = ReferenceCatalog(credentials=catalog.get("credentials"),
                                  allowlists=catalog.get("allowlists"),
                                  authorizations=catalog.get("authorizations"))

    def factory(database):
        return SmtpSettingsService(database, enabled=True,
                                   authority=SyntheticMailAuthority(),
                                   references=references, transport=SyntheticSmtp())

    return create_app(smtp_settings_factory=factory)


app = create_f1_app()
