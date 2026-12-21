"""Explicit source-only enrollment of live sessions into backup-external authority."""

import argparse
import os

from ptbe.db import Database
from ptbe.e4_revocation import RevocationLedger


def enroll_source(database, ledger):
    """Enroll the currently valid source sessions, never the restored snapshot."""
    with database.connection() as conn:
        rows = conn.execute("SELECT s.session_hash,s.actor_id FROM sessions s "
                            "JOIN actors a ON a.id=s.actor_id "
                            "JOIN accounts ac ON ac.actor_id=a.id "
                            "WHERE s.revoked=0 AND a.active=1 AND ac.email_verified_at IS NOT NULL "
                            "AND s.auth_epoch=a.auth_epoch ORDER BY s.session_hash").fetchall()
    for row in rows:
        ledger.register(row["session_hash"], row["actor_id"])
    return len(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-fenced", action="store_true")
    parser.add_argument("--realm", required=True)
    parser.add_argument("--ledger", required=True)
    parser.add_argument("--database", required=True)
    args = parser.parse_args()
    if not args.source_fenced or os.environ.get("APP_ENV") == "production":
        raise SystemExit("source-side fenced test enrollment only")
    database = Database(args.database, mode="runtime")
    ledger = RevocationLedger.initialize(args.ledger, args.realm)
    count = enroll_source(database, ledger)
    print("E4 authority enrolled", count, "sessions; revision", ledger.revision())


if __name__ == "__main__":
    main()
