"""One-shot R01b cutover after old writers have stopped; never run at API startup."""

import os
from pathlib import Path
import sys

from ptbe.db import Database
from ptbe.session_017 import (
    finalize_postgres_017,
    finalize_sqlite_017,
    verify_session_cutover,
)


def main():
    if sys.argv[1:] != ["--old-writers-stopped"]:
        raise SystemExit("R01b cutover requires --old-writers-stopped")
    url = os.environ.get("PTBE_DATABASE_URL")
    if not url:
        raise RuntimeError("migration database URL unavailable")
    database = Database(url, mode="runtime")
    suffix = "postgres" if database.postgres else "sqlite"
    source = (Path(__file__).resolve().parent / suffix / "017_session_public_id.sql").read_bytes()
    if database.postgres:
        finalize_postgres_017(database, source)
    else:
        with database.connection() as conn:
            finalize_sqlite_017(conn, source)
    if not verify_session_cutover(database):
        raise RuntimeError("R01b cutover not verified")
    print("R01b cutover verified", flush=True)


if __name__ == "__main__":
    main()
