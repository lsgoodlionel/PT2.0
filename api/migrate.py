"""One-shot migration entrypoint; run with migrator credentials before API runtime."""
import os

from ptbe.db import Database


def main():
    path = os.environ.get("PTBE_DATABASE_URL")
    if not path:
        raise RuntimeError("migration database URL unavailable")
    Database(path, mode="migrate")
    print("migration installed", flush=True)


if __name__ == "__main__":
    main()
