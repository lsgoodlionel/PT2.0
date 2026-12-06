"""Validate the fixed G01 storage intake and unchanged 015 ancestry."""

import argparse
import hashlib
import json
from pathlib import Path


root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--integrated-only", action="store_true")
args = parser.parse_args()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


prior_path = root / "integration-inputs-pre-g01-016.json"
prior = json.loads(prior_path.read_text())
allow = json.loads((root / "g01-storage-016-inputs.json").read_text())
full = json.loads((root / "integration-inputs.json").read_text())
assert allow["base_commit"] == "4d516edc40bb3487edc8370ab93f095847eacc4c"
assert allow["be_commit"] == "a2322a7c637dba1e45384b51ca2b0cb8a440be97"
assert allow["prior_manifest_sha256"] == full["prior_integrated_manifest_sha256"] == digest(prior_path)
assert len(prior["inputs"]) == 85 and len(full["inputs"]) == 88 and len(allow["changes"]) == 7
assert allow["publication_enabled"] is False
old = {item["destination"]: item for item in prior["inputs"]}
current = {item["destination"]: item for item in full["inputs"]}
changes = {item["destination"]: item for item in allow["changes"]}
assert len(old) == 85 and len(current) == 88 and len(changes) == 7
assert all(current[name] == item for name, item in old.items() if name not in changes)
assert set(current) - set(old) == set(changes) - set(old)
for name, item in changes.items():
    assert digest(root / name) == item["sha256"], name
    assert (root / name).stat().st_size == item["bytes"]
    assert current[name]["sha256"] == item["sha256"]
    if "be_source" in item:
        if not args.integrated_only:
            source = root.parent / item["be_source"]
            integrated = (root / name).read_bytes()
            assert integrated.split(b"\n", 1)[1] == source.read_bytes().split(b"\n", 1)[1]
            assert digest(source) == item["be_source_sha256"]
for name, sha in allow["old_migrations_sha256"].items():
    assert digest(root / "api/postgres" / name) == sha
assert len(allow["old_migrations_sha256"]) == 15
assert len(list((root / "api/postgres").glob("016_*.sql"))) == 1
assert '"016_g01_review_audit": "016_g01_review_audit.sql"' in (root / "api/entrypoint.py").read_text()
assert '"migration_state": "001-016_verified" if ready' in (root / "api/entrypoint.py").read_text()
assert "assert_publishable" in (root / "api/ptbe/kb_staging.py").read_text()
assert "PTBE_RECOVERY_CANDIDATE" in (root / "api/ptbe/app.py").read_text()
workflow = (root / ".github/workflows/v2-ci.yml").read_text()
assert "python3 scripts/check_g01_storage_016_inputs.py --integrated-only" in workflow
assert "python3 scripts/h02_export_isolated_pg.py" in workflow
assert 'DB_PASSWORD="$(openssl rand -hex 24)"' in workflow
assert "docker compose down -v --remove-orphans" in workflow
print("G01 016 storage intake passed: 7 changes, 81 prior inputs unchanged, 001–015 fixed")
