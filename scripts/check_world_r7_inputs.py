"""Verify the signed world-browse FE assets and preserved R6 service inputs."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--integrated-only", action="store_true")
args = parser.parse_args()


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


manifest_path = ROOT / "world-r7-inputs.json"
manifest = json.loads(manifest_path.read_text())
integrated = json.loads((ROOT / "integration-inputs.json").read_text())
assert manifest["base_commit"] == "42df8ce36b2f9886d31206407bb2046e1c9f5140"
assert digest(ROOT / "integration-inputs-pre-world-r7.json") == manifest["prior_integrated_manifest_sha256"]
assert integrated["world_r7_intake_manifest_sha256"] == digest(manifest_path)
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
for path in ("web/h01/index.html", "web/h02/index.html", "api/ptbe/read_api.py"):
    prior = next(item for item in json.loads((ROOT / "integration-inputs-pre-world-r7.json").read_text())["inputs"]
                 if item["destination"] == path)
    assert digest(ROOT / path) == prior["sha256"], path
print(f"World R7 {'integrated' if args.integrated_only else 'source'} gate passed: 3 FE assets, 49 inputs")
