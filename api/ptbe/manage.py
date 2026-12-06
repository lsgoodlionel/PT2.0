"""Controlled local invitation; challenge is captured privately, never printed."""
import argparse
import os
from .db import Database
from .email_activation import ActivationRejected, CaptureMailSink, invite_account


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["invite-account", "create-account"])
    parser.add_argument("--email", required=True)
    parser.add_argument("--read-level", type=int, choices=[1, 2, 3], default=1)
    parser.add_argument("--capture-file", help="local private test mailbox; may use PTBE_MAIL_CAPTURE")
    args = parser.parse_args()
    if os.environ.get("APP_ENV", "").lower() == "production":
        raise SystemExit("Local capture invitation is disabled in production")
    capture_file = args.capture_file or os.environ.get("PTBE_MAIL_CAPTURE")
    if not capture_file:
        raise SystemExit("Private local capture file is required")
    database = Database(os.environ.get("PTBE_DATABASE_URL") or
                        os.environ.get("PTBE_DATABASE", "./.local/ptbe.sqlite3"))
    try:
        actor_id = invite_account(database, args.email, CaptureMailSink(capture_file), args.read_level)
    except ActivationRejected as exc:
        raise SystemExit("Invitation rejected: " + str(exc)) from exc
    print("Invitation pending email activation; account id:", actor_id)


if __name__ == "__main__":
    main()
