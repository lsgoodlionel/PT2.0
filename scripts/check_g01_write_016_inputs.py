"""Validate the fixed BE G01 write intake against the signed 016 baseline."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess


root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--integrated-only", action="store_true")
args = parser.parse_args()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


prior_path = root / "integration-inputs-pre-g01-write-016.json"
prior = json.loads(prior_path.read_text())
allow = json.loads((root / "g01-write-016-inputs.json").read_text())
full = json.loads((root / "integration-inputs.json").read_text())
assert allow["base_commit"] == "cdbcfb64dc1056c6ab8f4250c4d2dcaaf8d44443"
assert allow["be_commit"] == "4b3b55f0918ab5d8271bda131d92d27dcca80c8d"
assert allow["prior_manifest_sha256"] == full["prior_integrated_manifest_sha256"] == digest(prior_path)
assert len(prior["inputs"]) == 88 and len(allow["changes"]) == 9 and len(full["inputs"]) == 94
assert allow["feature_default_off"] and allow["production_write_disabled"]
assert not allow["publication_enabled"]
old = {item["destination"]: item for item in prior["inputs"]}
current = {item["destination"]: item for item in full["inputs"]}
changed = {item["destination"]: item for item in allow["changes"]}
assert len(old) == 88 and len(current) == 94 and len(changed) == 9
assert set(current) - set(old) == set(changed) - set(old)
assert all(current[name] == item for name, item in old.items() if name not in changed)
for name, item in changed.items():
    path = root / name
    assert digest(path) == item["sha256"] and path.stat().st_size == item["bytes"], name
    assert current[name] == item
    if not args.integrated_only:
        source = subprocess.check_output(["git", "show", f"{allow['be_commit']}:{name}"], cwd=root)
        assert hashlib.sha256(source).hexdigest() == item["sha256"], name
assert digest(root / "api/postgres/016_g01_review_audit.sql") == allow["migration_016_pg_sha256"]
assert digest(root / "api/sqlite/016_g01_review_audit.sql") == allow["migration_016_sqlite_sha256"]
assert digest(root / "api/contracts/g01-write-016-r16.json") == allow["contract_sha256"]
contract = json.loads((root / "api/contracts/g01-write-016-r16.json").read_text())
assert contract["new_migration"] is None and contract["publication_enabled"] is False
assert contract["real_rights_approved"] is False and len(contract["endpoints"]) == 4
app = (root / "api/ptbe/app.py").read_text()
for marker in ("PTBE_G01_WRITE_CANDIDATE", "PTBE_SOURCE_READ_CANDIDATE",
               "PTBE_G01_READWRITE_CANDIDATE", '!= "production"'):
    assert marker in app
assert "PTBE_G01_WRITE_CANDIDATE" not in (root / "compose.yaml").read_text()
assert "assert_publishable" in (root / "api/ptbe/kb_staging.py").read_text()
assert '"migration_state": "001-016_verified" if ready' in (root / "api/entrypoint.py").read_text()
workflow = (root / ".github/workflows/v2-ci.yml").read_text()
assert "python3 scripts/check_g01_write_016_inputs.py --integrated-only" in workflow
for command in ("scripts/smoke.py", "scripts/h_preview_smoke.py", "scripts/session_read_smoke.py",
                "scripts/world_r8_pg_smoke.py", "scripts/world_r9_anchor_pg_smoke.py",
                "scripts/auth_smoke.py", "scripts/w2_personal_same_origin_smoke.py",
                "scripts/h01_activation_smoke.py", "scripts/h02_export_isolated_pg.py",
                "scripts/w3_source_use_smoke.py"):
    assert command in workflow
assert 'printf \'DB_PASSWORD=%s\\n\' "$DB_PASSWORD" >> "$GITHUB_ENV"' in workflow
assert "docker compose down -v --remove-orphans" in workflow
print("G01 write 016 input gate passed: 9 BE changes, 85 prior entries unchanged, 016 fixed")
