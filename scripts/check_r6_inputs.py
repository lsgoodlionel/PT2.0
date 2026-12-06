"""Check the R6 FE-only intake without changing W2/C2/H02 API inputs."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--prepare", action="store_true", help="verify the W2 baseline before FE handoff")
parser.add_argument("--integrated-only", action="store_true")
args = parser.parse_args()


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


baseline = ROOT / "integration-inputs-pre-r6.json"
if args.prepare:
    assert baseline.exists()
    assert digest(baseline) == digest(ROOT / "integration-inputs.json")
    assert len(json.loads(baseline.read_text())["inputs"]) == 49
    print("R6 preparation gate passed: frozen W2 49-input baseline")
    raise SystemExit(0)

manifest_path = ROOT / "r6-inputs.json"
manifest = json.loads(manifest_path.read_text())
integrated = json.loads((ROOT / "integration-inputs.json").read_text())
assert digest(baseline) == manifest["prior_integrated_manifest_sha256"]
assert integrated["r6_intake_manifest_sha256"] == digest(manifest_path)
assert len(manifest["fe_asset_allowlist"]) == 3
for entry in manifest["fe_asset_allowlist"]:
    if not args.integrated_only:
        assert digest(ROOT.parent / entry["source"]) == entry["sha256"], entry["source"]
    assert digest(ROOT / entry["destination"]) == entry["sha256"], entry["destination"]
for rel, expected in manifest["engineering_files"].items():
    assert digest(ROOT / rel) == expected, rel

html = (ROOT / "web/index.html").read_text()
for entry in manifest["fe_asset_allowlist"][1:]:
    assert "/assets/" + Path(entry["destination"]).name in html
for old in manifest["removed_main_assets"]:
    assert not (ROOT / old).exists(), old
    assert Path(old).name not in html
assert len(integrated["inputs"]) == 49
assert "same_origin(request, origin)" in (ROOT / "api/ptbe/app.py").read_text()
assert "H01 migration preflight blocked:" in (ROOT / "api/ptbe/db.py").read_text()
assert "007_personal_trees" in (ROOT / "api/entrypoint.py").read_text()
print(f"R6 {'integrated' if args.integrated_only else 'source'} gate passed: 3 FE assets, 49 inputs")
