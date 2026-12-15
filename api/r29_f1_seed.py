"""One-time synthetic F1 account and non-owner SMTP role in a disposable PG project."""

import json
import os
import secrets
from datetime import datetime, timedelta, timezone

from psycopg import sql

from ptbe.db import Database
from ptbe.domain import now
from ptbe.smtp_settings_candidate import install_candidate_schema


def main():
    if (os.environ.get("APP_ENV") != "test" or
            not os.environ.get("PT2_PROJECT_NAME", "").startswith("pt2_ci_r29_f1_") or
            "@db:5432/pt2" not in os.environ.get("PTBE_DATABASE_URL", "") or
            not os.environ.get("R29_F1_SMTP_RUNTIME_PASSWORD")):
        raise RuntimeError("F1 disposable PG seed closed")
    db = Database(os.environ["PTBE_DATABASE_URL"], mode="runtime")
    install_candidate_schema(db)
    actor_id = "f1-mail-" + secrets.token_hex(8)
    email = "f1-mail-" + secrets.token_hex(8) + "@example.invalid"
    password = secrets.token_urlsafe(24)
    db.add_password_account(actor_id, email, password, 1)
    with db.transaction() as conn:
        conn.execute("UPDATE accounts SET email_verified_at=? WHERE actor_id=?", (now(), actor_id))
        expiry = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
        conn.execute("INSERT INTO role_grants(actor_id,role,domain_code,expires_at) "
                     "VALUES (?,?,?,?)", (actor_id, "mail_admin", "*", expiry))
        conn.raw.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
            sql.Identifier("e3_runtime"),
            sql.Literal(os.environ["R29_F1_SMTP_RUNTIME_PASSWORD"])))
        conn.execute("GRANT USAGE ON SCHEMA public TO e3_runtime")
        conn.execute("GRANT SELECT ON schema_migrations,actors,accounts,sessions,"
                     "role_grants,h01_delivery,r29_smtp_settings,r29_smtp_actions,"
                     "r29_smtp_audit TO e3_runtime")
        conn.execute("GRANT UPDATE ON r29_smtp_settings TO e3_runtime")
        conn.execute("GRANT INSERT ON r29_smtp_actions,r29_smtp_audit TO e3_runtime")
    print(json.dumps({"email": email, "password": password}))


if __name__ == "__main__":
    main()
