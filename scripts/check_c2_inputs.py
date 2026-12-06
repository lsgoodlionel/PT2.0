"""Verify the frozen C2 lineage intake and integrated target files."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BE = ROOT.parent / "BE-C2"
PT2 = ROOT.parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--integrated-only", action="store_true")
args = parser.parse_args()
manifest = json.loads((ROOT / "c2-inputs.json").read_text())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


assert digest(ROOT / "integration-inputs-pre-c2.json") == manifest["prior_integrated_manifest_sha256"]
if not args.integrated_only:
    handoff_path = BE / "contracts/c2-handoff-v1.json"
    assert digest(handoff_path) == manifest["be_handoff_sha256"]
    handoff = json.loads(handoff_path.read_text())
    assert handoff["migration_order"][-2:] == ["005_email_activation", "006_authorized_export"]
    for rel, expected in handoff["files_sha256"].items():
        assert digest(BE / rel) == expected, rel
    assert digest(PT2 / "交付/W1/KB-候选包-v0.3/manifest.json") == manifest["kb_base_manifest_sha256"]
    assert digest(PT2 / "交付/W1/KB-C2-POSTGRES/derived-candidate/manifest.json") == manifest["kb_derived_manifest_sha256"]
for item in manifest["allowlist"]:
    if not args.integrated_only:
        assert digest(BE / item["source"].removeprefix("BE-C2/")) == item["sha256"]
    assert digest(ROOT / item["destination"]) == item["sha256"], item["destination"]
for rel, expected in manifest["engineering_files"].items():
    assert digest(ROOT / rel) == expected, rel

paths = json.loads((ROOT / "api/contracts/openapi-v1.json").read_text())["paths"]
assert "/api/v1/ops/kb/packages/{package_id}/preview" in paths
assert "/api/v1/exports/{export_id}/download" in paths
assert "same_origin(request, origin)" in (ROOT / "api/ptbe/app.py").read_text()
assert "H01 migration preflight blocked:" in (ROOT / "api/ptbe/db.py").read_text()
print(f"C2 {'integrated' if args.integrated_only else 'source'} gate passed: "
      f"{len(manifest['allowlist'])} frozen inputs")
