"""Check frozen H02 source intake and the committed integrated candidate."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BE = ROOT.parent / "BE-H02"
FE = ROOT.parent / "FE-H02"
parser = argparse.ArgumentParser()
parser.add_argument("--integrated-only", action="store_true")
args = parser.parse_args()
manifest = json.loads((ROOT / "h02-inputs.json").read_text())
assert sha256((ROOT / "integration-inputs-pre-h02.json").read_bytes()).hexdigest() == (
    manifest["prior_integrated_manifest_sha256"])
assert sha256((ROOT / "h01-inputs.json").read_bytes()).hexdigest() == (
    manifest["prior_h01_manifest_sha256"])
assert sha256((ROOT / "api/postgres/005_email_activation.sql").read_bytes()).hexdigest() == (
    manifest["h01_migration_sha256"])
if not args.integrated_only:
    handoff_bytes = (BE / "contracts/h02-handoff-v1.json").read_bytes()
    assert sha256(handoff_bytes).hexdigest() == manifest["be_handoff_sha256"]
    handoff = json.loads(handoff_bytes)
    assert handoff["frozen_h01_handoff_sha256"] == manifest["frozen_h01_handoff_sha256"]
    assert handoff["migration_order"] == manifest["migration_order"]
    assert handoff["export_paths"] == manifest["export_paths"]
    for path, expected in handoff["files_sha256"].items():
        assert sha256((BE / path).read_bytes()).hexdigest() == expected, path
for entry in manifest["allowlist"]:
    if not args.integrated_only:
        source = entry["source"].removeprefix("BE-H02/")
        assert handoff["files_sha256"][source] == entry["source_sha256"]
    assert sha256((ROOT / entry["destination"]).read_bytes()).hexdigest() == entry["integrated_sha256"]
for entry in manifest["fe_page_allowlist"]:
    if not args.integrated_only:
        source = entry["source"].removeprefix("FE-H02/")
        assert sha256((FE / source).read_bytes()).hexdigest() == entry["sha256"]
    assert sha256((ROOT / entry["destination"]).read_bytes()).hexdigest() == entry["sha256"]
for path, expected in manifest["engineering_files"].items():
    assert sha256((ROOT / path).read_bytes()).hexdigest() == expected, path
app = (ROOT / "api/ptbe/app.py").read_text()
db = (ROOT / "api/ptbe/db.py").read_text()
assert "same_origin(request, origin)" in app and "register_ops_routes" in app
assert "H01 migration preflight blocked:" in db
assert "006_authorized_export" in (ROOT / "api/entrypoint.py").read_text()
paths = json.loads((ROOT / "api/contracts/openapi-v1.json").read_text())["paths"]
for path in ("/api/v1/auth/activate", "/api/v1/ops/kb/packages/{package_id}/preview",
             "/api/v1/exports", "/api/v1/exports/{export_id}/download"):
    assert path in paths
print(f"H02 {'integrated' if args.integrated_only else 'source'} gate passed: "
      f"{len(manifest['allowlist'])} BE inputs and {len(manifest['fe_page_allowlist'])} FE assets")
