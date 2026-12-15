"""Run the export smoke against a disposable PG container on an existing network."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import secrets
import subprocess
import time
from urllib.parse import quote

from ci_isolation import is_i1_ci_project


ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--env-file")
parser.add_argument("--i1-db-service", choices=["h02_db"])
args = parser.parse_args()
compose = ["docker", "compose"] + (["--env-file", args.env_file] if args.env_file else [])
config = json.loads(subprocess.check_output(compose + ["config", "--format", "json"], text=True))
project = config["name"]
network = config["networks"]["internal"]["name"]
image = project + "-api"
subprocess.run(["docker", "network", "inspect", network], capture_output=True, check=True)
subprocess.run(["docker", "image", "inspect", image], capture_output=True, check=True)

name = "pt2_h02_smoke_db_" + secrets.token_hex(5)
password = secrets.token_urlsafe(30)
db_name = "pt2_h02_smoke"
started = False
if args.i1_db_service:
    if not is_i1_ci_project(config):
        raise SystemExit("I1 H02 requires a dedicated I1 H4 project")
    service = config["services"][args.i1_db_service]
    volumes = service.get("volumes", [])
    if (service.get("ports") or service["image"] != "postgres:16-alpine"
            or set(service["networks"]) != {"internal"}
            or len(volumes) != 1 or volumes[0]["type"] != "volume"
            or volumes[0]["source"] != "h02_data"
            or volumes[0]["target"] != "/var/lib/postgresql/data"):
        raise SystemExit("I1 H02 requires a dedicated PostgreSQL volume and internal network")
    password = service["environment"]["POSTGRES_PASSWORD"]
    name = args.i1_db_service
    db_exec = compose + ["exec", "-T", name]
else:
    db_exec = ["docker", "exec", "-i", name]


def run_probe(database, source, extra_env=()):
    env = ["-e", "PTBE_DATABASE_URL=postgresql://pt2:" + quote(password, safe="")
           + "@" + name + ":5432/" + database, *extra_env]
    if args.i1_db_service:
        command = compose + ["exec", "-T", *env, "api", "python", "-"]
    else:
        command = ["docker", "run", "--rm", "-i", "--network", network,
                   *env, image, "python", "-"]
    return subprocess.run(command, input=source, text=True, capture_output=True)


try:
    if not args.i1_db_service:
        subprocess.run(
            ["docker", "run", "-d", "--rm", "--network", network, "--name", name,
             "-e", "POSTGRES_DB=" + db_name, "-e", "POSTGRES_USER=pt2",
             "-e", "POSTGRES_PASSWORD=" + password, "postgres:16-alpine"],
            capture_output=True, check=True,
        )
        started = True
    for _ in range(40):
        ready = subprocess.run(db_exec + ["pg_isready", "-U", "pt2",
                                "-d", db_name], capture_output=True)
        if ready.returncode == 0:
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("Disposable PG did not become ready")
    source = (ROOT / "scripts/h02_export_pg_smoke.py").read_text()
    result = run_probe(db_name, source, ("-e", "PT2_PROJECT_NAME=pt2_ci_h02_export",
                                         "-e", "PT2_H02_EXPORT_SMOKE=1"))
    if result.returncode != 0:
        raise RuntimeError("Disposable PostgreSQL export smoke failed")
    print(result.stdout.strip())

    legacy_name = "pt2_h01_legacy"
    subprocess.run(
        db_exec + ["psql", "-U", "pt2", "-d", "postgres",
         "-v", "ON_ERROR_STOP=1", "-c", "CREATE DATABASE " + legacy_name],
        capture_output=True, check=True,
    )

    def legacy_sql(source):
        return subprocess.run(
            db_exec + ["psql", "-U", "pt2", "-d", legacy_name,
             "-v", "ON_ERROR_STOP=1", "-t", "-A"],
            input=source, text=True, capture_output=True, check=True,
        ).stdout.strip()

    migrations = (
        ("001_initial", "schema_v1.sql"), ("002_concept_type", "002_concept_type.sql"),
        ("003_kb_staging", "003_kb_staging.sql"),
        ("004_kb_package_reviews", "004_kb_package_reviews.sql"),
    )
    for _, filename in migrations:
        legacy_sql((ROOT / "api/postgres" / filename).read_text())
    legacy_sql("CREATE TABLE schema_migrations (version TEXT PRIMARY KEY,"
               "checksum TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT now());")
    for version, filename in migrations:
        checksum = sha256((ROOT / "api/postgres" / filename).read_bytes()).hexdigest()
        legacy_sql(f"INSERT INTO schema_migrations(version,checksum)"
                   f" VALUES ('{version}','{checksum}');")
    legacy_sql("INSERT INTO actors(id) VALUES ('legacy');"
               "INSERT INTO accounts(actor_id,email,password_hash,created_at)"
               " VALUES ('legacy',' legacy@example.invalid ','synthetic','2026-01-01T00:00:00Z');")
    check = run_probe(
        legacy_name,
        "import os\nfrom ptbe.db import Database\n"
              "try:\n Database(os.environ['PTBE_DATABASE_URL'])\n"
              "except RuntimeError as e:\n"
              " assert 'noncanonical_count=1, canonical_collision_count=0' in str(e)\n"
              " print('H01 preflight blocked before 005')\n"
              "else:\n raise AssertionError('H01 preflight lost')\n",
    )
    if check.returncode != 0:
        raise RuntimeError("Inherited H01 migration preflight failed")
    assert legacy_sql("SELECT count(*) FROM schema_migrations"
                      " WHERE version IN ('005_email_activation','006_authorized_export');") == "0"
    print("Inherited H01 canonical email preflight blocked 005/006 without rewriting rows")
finally:
    if started:
        subprocess.run(["docker", "stop", name], capture_output=True)
