"""Check the fixed G01 R01 trigger repair and preserved runtime input set."""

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


prior_path = root / "integration-inputs-pre-g01-trigger-r01.json"
allow_path = root / "g01-trigger-r01-r16-inputs.json"
prior = json.loads(prior_path.read_text())
allow = json.loads(allow_path.read_text())
full = json.loads((root / "integration-inputs.json").read_text())
assert allow["base_commit"] == "fc8d2f15c2722692e373d34ac5f2f0d334f0331e"
assert allow["be_commit"] == "53ef7888cb7769b410d2f81b1cb4f503e34ea30c"
assert allow["prior_manifest_sha256"] == full["prior_integrated_manifest_sha256"] == digest(prior_path)
assert full["g01_trigger_r01_r16_manifest_sha256"] == digest(allow_path)
assert len(prior["inputs"]) == 104 and len(allow["changes"]) == 2 and len(full["inputs"]) == 105
assert allow["production_write_disabled"] and not allow["publication_enabled"]
old = {item["destination"]: item for item in prior["inputs"]}
current = {item["destination"]: item for item in full["inputs"]}
changed = {item["destination"]: item for item in allow["changes"]}
assert len(old) == 104 and len(current) == 105 and len(changed) == 2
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
db = (root / "api/ptbe/db.py").read_text()
for marker in ("tgenabled", "tgrelid", "session_replication_role", "expected_triggers", "kb_g01_immutable"):
    assert marker in db
assert "PTBE_DATABASE_MODE" not in (root / "compose.yaml").read_text()
workflow = (root / ".github/workflows/v2-ci.yml").read_text()
assert "python3 scripts/check_g01_trigger_r01_r16_inputs.py --integrated-only" in workflow
for command in ("scripts/smoke.py", "scripts/h_preview_smoke.py", "scripts/session_read_smoke.py",
                "scripts/world_r8_pg_smoke.py", "scripts/world_r9_anchor_pg_smoke.py",
                "scripts/auth_smoke.py", "scripts/w2_personal_same_origin_smoke.py",
                "scripts/h01_activation_smoke.py", "scripts/h02_export_isolated_pg.py",
                "scripts/w3_source_use_smoke.py"):
    assert command in workflow
assert 'printf \'DB_PASSWORD=%s\\n\' "$DB_PASSWORD" >> "$GITHUB_ENV"' in workflow
assert "docker compose down -v --remove-orphans" in workflow
print("G01 R01 trigger input gate passed: 2 BE files, 103 prior inputs unchanged, 016 fixed")
