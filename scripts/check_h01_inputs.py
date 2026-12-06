"""Verify the BE-H01 intake and deliberately integrated files."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BE = ROOT.parent / "BE-H01"
FE = ROOT.parent / "FE-H01"
parser = argparse.ArgumentParser()
parser.add_argument("--integrated-only", action="store_true",
                    help="Check the committed tree without external BE workspaces")
args = parser.parse_args()
manifest = json.loads((ROOT / "h01-inputs.json").read_text())
assert sha256((ROOT / "integration-inputs-pre-h01.json").read_bytes()).hexdigest() == (
    manifest["prior_integrated_manifest_sha256"])
if not args.integrated_only:
    handoff_path = BE / "contracts/h01-handoff-v1.json"
    handoff_bytes = handoff_path.read_bytes()
    assert sha256(handoff_bytes).hexdigest() == manifest["be_handoff_sha256"]
    handoff = json.loads(handoff_bytes)
    assert handoff["frozen_be_handoff_sha256"] == manifest["frozen_be_handoff_sha256"]
    assert sha256((BE / "contracts/ops-handoff-v1.json").read_bytes()).hexdigest() == (
        manifest["frozen_be_handoff_sha256"])
    assert handoff["migration_order"] == manifest["migration_order"]
    assert handoff["auth_paths"] == manifest["auth_paths"]
    for path, expected in handoff["files_sha256"].items():
        assert sha256((BE / path).read_bytes()).hexdigest() == expected, path
for entry in manifest["allowlist"]:
    if not args.integrated_only:
        source = entry["source"].removeprefix("BE-H01/")
        assert handoff["files_sha256"][source] == entry["source_sha256"]
    assert sha256((ROOT / entry["destination"]).read_bytes()).hexdigest() == entry["integrated_sha256"]
for entry in manifest["fe_page_allowlist"]:
    if not args.integrated_only:
        source = entry["source"].removeprefix("FE-H01/")
        assert sha256((FE / source).read_bytes()).hexdigest() == entry["sha256"]
    assert sha256((ROOT / entry["destination"]).read_bytes()).hexdigest() == entry["sha256"]
for path, expected in manifest["engineering_files"].items():
    assert sha256((ROOT / path).read_bytes()).hexdigest() == expected, path
assert "same_origin(request, origin)" in (ROOT / "api/ptbe/app.py").read_text()
assert "register_ops_routes" in (ROOT / "api/ptbe/app.py").read_text()
assert "005_email_activation" in (ROOT / "api/entrypoint.py").read_text()
print(f"H01 {'integrated' if args.integrated_only else 'source'} gate passed: "
      f"{len(manifest['allowlist'])} allowlisted inputs")
