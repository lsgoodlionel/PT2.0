"""Verify the W3 source storage/read preintake boundary; this grants no publication."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys


root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--source-check", action="store_true")
args = parser.parse_args()
gate = json.loads((root / "w3-source-read-r16-gate.json").read_text())
assert gate["contract_version"] == "w3-source-read-intake-gate-r16-v1"
assert gate["state"] == "preintake_no_be_handoff"
assert gate["base_commit"] == "d26a510daf49b6c895af4015d32a180cd100a68e"
assert gate["formal_commit_at_preparation"] == "cae9ff43b967ee34f6030f5960bcbe8932ff937d"
assert gate["source_origin_commit"] == "456a9426a982418ae252812e233989cc2a61dc91"
assert gate["migration_number_assigned"] is None
assert gate["recovery_migration_number_assigned"] is None
assert gate["publication_enabled"] is False
assert gate["account_recovery_separate"] is True
assert gate["expected_entity_order"][-1] == "release_event_and_head_later"

for name, expected in gate["baseline_sha256"].items():
    assert sha256((root / name).read_bytes()).hexdigest() == expected, name
assert not list((root / "api/postgres").glob("014_*.sql"))
assert "assert_publishable" in (root / "api/ptbe/kb_staging.py").read_text()
subprocess.run([sys.executable, str(root / "scripts/check_w3_source_snapshot_r16.py")],
               cwd=root, check=True)
if args.source_check:
    contract = root.parent / "BE-ACCOUNT-RECOVERY/account-recovery-v1.json"
    assert sha256(contract.read_bytes()).hexdigest() == gate["account_recovery_contract_sha256"]
print("W3 source read preintake gate passed: 012/013 fixed, source/account numbering open, release closed")
