"""Verify the frozen R02–R05 synthetic gate without claiming release readiness."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess


root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--evidence-dir", type=Path)
args = parser.parse_args()
contract = json.loads((root / "g01-r02-r05-gate.json").read_text())
assert contract["base_commit"] == "1c74b158234270f43241ea6a298be45f8b314f70"
assert not contract["product_code_changed"] and not contract["migration_001_016_changed"]
assert not contract["production_config_changed"] and not contract["production_grants_approved"]
assert contract["scope"]["r02_full_enabled_routes"] == "not_verified"
assert contract["scope"]["r04_six_fault_points"] == "not_verified"
assert not contract["publication_enabled"]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


for name, expected in contract["scripts"].items():
    assert digest(root / name) == expected, name
for name in ("api/ptbe/db.py", "api/entrypoint.py", "compose.yaml",
             ".github/workflows/v2-ci.yml", "api/postgres/016_g01_review_audit.sql",
             "api/sqlite/016_g01_review_audit.sql"):
    original = subprocess.check_output(["git", "show", contract["base_commit"] + ":" + name], cwd=root)
    assert hashlib.sha256(original).hexdigest() == digest(root / name), name
if args.evidence_dir:
    for name, expected in contract["evidence"].items():
        assert digest(args.evidence_dir / name) == expected, name
print("G01 R02–R05 synthetic gate fixed; production readiness remains unapproved")
