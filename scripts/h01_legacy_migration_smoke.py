"""Prove unsafe 001-004 email rows block 005 before any account rewrite."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--env-file")
args = parser.parse_args()
compose = ["docker", "compose"] + (["--env-file", args.env_file] if args.env_file else [])
config = json.loads(subprocess.check_output(compose + ["config", "--format", "json"], text=True))
if not config["name"].startswith("pt2_ci_"):
    raise SystemExit("Refusing legacy migration probe outside a disposable Compose project")


def run(arguments, source=None):
    result = subprocess.run(compose + arguments, input=source, text=True,
                            capture_output=True, check=True)
    return result.stdout.strip()


def psql(sql):
    return run(["exec", "-T", "db", "psql", "-U", "pt2", "-d", "pt2",
                "-v", "ON_ERROR_STOP=1", "-t", "-A"], sql)


migrations = [
    ("001_initial", "schema_v1.sql"),
    ("002_concept_type", "002_concept_type.sql"),
    ("003_kb_staging", "003_kb_staging.sql"),
    ("004_kb_package_reviews", "004_kb_package_reviews.sql"),
]
run(["build", "api"])
for label, emails in (
    ("case_variant", ("Case@example.invalid", "case@example.invalid")),
    ("outer_whitespace", (" legacy@example.invalid ",)),
):
    run(["up", "-d", "--wait", "db"])
    try:
        for _, filename in migrations:
            psql((ROOT / "api/postgres" / filename).read_text())
        psql("CREATE TABLE schema_migrations (version TEXT PRIMARY KEY,"
             "checksum TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT now());")
        for version, filename in migrations:
            checksum = sha256((ROOT / "api/postgres" / filename).read_bytes()).hexdigest()
            psql(f"INSERT INTO schema_migrations(version,checksum)"
                 f" VALUES ('{version}','{checksum}');")
        for index, email in enumerate(emails):
            psql(f"INSERT INTO actors(id) VALUES ('legacy-{index}');"
                 f"INSERT INTO accounts(actor_id,email,password_hash,created_at)"
                 f" VALUES ('legacy-{index}','{email}','synthetic','2026-01-01T00:00:00Z');")
        result = run(["run", "--rm", "--no-deps", "api", "python", "-"],
                     "import os\nfrom ptbe.db import Database\n"
                     "try:\n Database(os.environ['PTBE_DATABASE_URL'])\n"
                     "except RuntimeError as error:\n"
                     " assert str(error).startswith('H01 migration preflight blocked:')\n"
                     " print(str(error))\n"
                     "else:\n raise AssertionError('unsafe email rows passed migration')\n")
        if label == "case_variant":
            assert "noncanonical_count=1, canonical_collision_count=1" in result
        else:
            assert "noncanonical_count=1, canonical_collision_count=0" in result
        assert psql("SELECT count(*) FROM schema_migrations "
                    "WHERE version='005_email_activation';") == "0"
        assert psql("SELECT count(*) FROM information_schema.columns "
                    "WHERE table_name='accounts' AND column_name='email_verified_at';") == "0"
        print(label + ": " + result.rsplit("\n", 1)[-1] +
              "; blocked before 005; legacy rows preserved")
    finally:
        run(["down", "-v"])
