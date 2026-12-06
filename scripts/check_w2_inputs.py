"""Check frozen W2 BE/FE sources and the isolated integrated candidate."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BE = ROOT.parent / "BE-W2"
FE = ROOT.parent / "FE"
parser = argparse.ArgumentParser()
parser.add_argument("--integrated-only", action="store_true")
args = parser.parse_args()
manifest = json.loads((ROOT / "w2-inputs.json").read_text())
integrated = json.loads((ROOT / "integration-inputs.json").read_text())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


assert digest(ROOT / "integration-inputs-pre-w2.json") == manifest["prior_integrated_manifest_sha256"]
assert integrated["w2_intake_manifest_sha256"] == digest(ROOT / "w2-inputs.json")
assert manifest["migration_order"][-2:] == ["006_authorized_export", "007_personal_trees"]
if not args.integrated_only:
    handoff_path = BE / "contracts/w2-personal-tree-handoff-v1.json"
    assert digest(handoff_path) == manifest["be_handoff_sha256"]
    handoff = json.loads(handoff_path.read_text())
    assert handoff["frozen_c2_handoff_sha256"] == manifest["frozen_c2_handoff_sha256"]
    assert handoff["migration_order"] == manifest["migration_order"]
    for rel, expected in handoff["files_sha256"].items():
        assert digest(BE / rel) == expected, rel
for entry in manifest["be_allowlist"]:
    if not args.integrated_only:
        assert digest(BE / entry["source"].removeprefix("BE-W2/")) == entry["source_sha256"]
    assert digest(ROOT / entry["destination"]) == entry["integrated_sha256"], entry["destination"]
for entry in manifest["fe_asset_allowlist"]:
    if not args.integrated_only:
        assert digest(FE / entry["source"].removeprefix("FE/")) == entry["sha256"]
    assert digest(ROOT / entry["destination"]) == entry["sha256"], entry["destination"]
for rel, expected in manifest["engineering_files"].items():
    assert digest(ROOT / rel) == expected, rel

app = (ROOT / "api/ptbe/app.py").read_text()
db = (ROOT / "api/ptbe/db.py").read_text()
assert "same_origin(request, origin)" in app and "register_personal_tree_routes" in app
assert "register_export_routes" in app and "register_ops_routes" in app
assert "H01 migration preflight blocked:" in db and "007_personal_trees" in db
paths = json.loads((ROOT / "api/contracts/openapi-v1.json").read_text())["paths"]
for path in ("/api/v1/auth/activate", "/api/v1/ops/kb/packages/{package_id}/preview",
             "/api/v1/exports/{export_id}/download", "/api/v1/personal-trees",
             "/api/v1/personal-trees/{tree_id}"):
    assert path in paths
html = (ROOT / "web/index.html").read_text()
for entry in manifest["fe_asset_allowlist"][1:]:
    assert "/assets/" + Path(entry["destination"]).name in html
print(f"W2 {'integrated' if args.integrated_only else 'source'} gate passed: "
      f"{len(manifest['be_allowlist'])} BE targets and {len(manifest['fe_asset_allowlist'])} FE assets")
