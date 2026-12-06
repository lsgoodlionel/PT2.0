"""Verify R9 preparation or the eventual signed FE-R9 intake."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--prepare", action="store_true")
parser.add_argument("--integrated-only", action="store_true")
args = parser.parse_args()


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


baseline = ROOT / "integration-inputs-pre-world-r9.json"
prior = json.loads(baseline.read_text())
assert len(prior["inputs"]) == 49
if args.prepare:
    assert digest(baseline) == digest(ROOT / "integration-inputs.json")
    for rel in ("web/h01/index.html", "web/h02/index.html", "api/ptbe/read_api.py"):
        expected = next(item["sha256"] for item in prior["inputs"] if item["destination"] == rel)
        assert digest(ROOT / rel) == expected, rel
    print("R9 preparation gate passed: R8 49-input baseline and preserved API/independent pages")
    raise SystemExit(0)

manifest_path = ROOT / "world-r9-inputs.json"
manifest = json.loads(manifest_path.read_text())
integrated = json.loads((ROOT / "integration-inputs.json").read_text())
assert manifest["base_commit"] == "3df2987b8bb78a645da8f2ff012c7f352edbca78"
assert manifest["prior_integrated_manifest_sha256"] == digest(baseline)
assert integrated["world_r9_intake_manifest_sha256"] == digest(manifest_path)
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
for rel in ("web/h01/index.html", "web/h02/index.html", "api/ptbe/read_api.py"):
    expected = next(item["sha256"] for item in prior["inputs"] if item["destination"] == rel)
    assert digest(ROOT / rel) == expected, rel
assert "same_origin(request, origin)" in (ROOT / "api/ptbe/app.py").read_text()
assert "H01 migration preflight blocked:" in (ROOT / "api/ptbe/db.py").read_text()
assert "007_personal_trees" in (ROOT / "api/entrypoint.py").read_text()
print(f"R9 {'integrated' if args.integrated_only else 'source'} gate passed: 3 FE assets, 49 inputs")
