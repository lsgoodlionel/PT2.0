"""Verify the reviewed, default-off R02 readiness candidate input set."""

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


prior_path = root / "integration-inputs-pre-g01-r02-readiness.json"
allow_path = root / "g01-r02-readiness-r16-inputs.json"
prior = json.loads(prior_path.read_text())
allow = json.loads(allow_path.read_text())
full = json.loads((root / "integration-inputs.json").read_text())
assert allow["base_commit"] == "ee0923b5bea2db29b9737e4d7e6c6cdbf972eebe"
assert allow["be_base_commit"] == "1c74b158234270f43241ea6a298be45f8b314f70"
assert allow["be_commit"] == "3f4e11b5f4c8dd5057089f9030d7fcf122c2b2c3"
assert allow["prior_manifest_sha256"] == full["prior_integrated_manifest_sha256"] == digest(prior_path)
assert full["g01_r02_readiness_manifest_sha256"] == digest(allow_path)
assert len(prior["inputs"]) == 105 and len(allow["changes"]) == 6 and len(full["inputs"]) == 110
assert allow["candidate_flag_default_off"] and not allow["full_app_matrix_signed"]
assert not allow["publication_enabled"]
old = {item["destination"]: item for item in prior["inputs"]}
current = {item["destination"]: item for item in full["inputs"]}
changed = {item["destination"]: item for item in allow["changes"]}
assert len(old) == 105 and len(current) == 110 and len(changed) == 6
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
assert "PTBE_R02_READINESS_CANDIDATE" not in (root / "compose.yaml").read_text()
assert "FULL_APP_MATRIX_SIGNED = False" in (root / "api/r02_readiness.py").read_text()
workflow = (root / ".github/workflows/v2-ci.yml").read_text()
assert "python3 scripts/check_g01_r02_readiness_inputs.py --integrated-only" in workflow
for command in ("scripts/smoke.py", "scripts/h_preview_smoke.py", "scripts/session_read_smoke.py",
                "scripts/world_r8_pg_smoke.py", "scripts/world_r9_anchor_pg_smoke.py",
                "scripts/auth_smoke.py", "scripts/w2_personal_same_origin_smoke.py",
                "scripts/h01_activation_smoke.py", "scripts/h02_export_isolated_pg.py",
                "scripts/w3_source_use_smoke.py"):
    assert command in workflow
assert 'printf \'DB_PASSWORD=%s\\n\' "$DB_PASSWORD" >> "$GITHUB_ENV"' in workflow
assert "docker compose down -v --remove-orphans" in workflow
print("G01 R02 readiness input gate passed: 6 BE files, 104 prior inputs unchanged, 016 fixed")
