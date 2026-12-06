"""Verify the DEPTH-01 main Web replacement and its frozen W2 base."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--integrated-only", action="store_true")
args = parser.parse_args()


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


manifest = json.loads((root / "depth-01-inputs.json").read_text())
prior_path = root / "integration-inputs-pre-depth-01.json"
prior = json.loads(prior_path.read_text())
current = json.loads((root / "integration-inputs.json").read_text())
assert manifest["base_commit"] == "b608da06741b3f1ae980c87f12a785acf50f5279"
assert digest(prior_path) == manifest["prior_integrated_manifest_sha256"]
assert digest(root / "w2-story-inputs.json") == manifest["w2_story_manifest_sha256"]
assert current["depth_01_intake_manifest_sha256"] == digest(root / "depth-01-inputs.json")
assert len(prior["inputs"]) == len(current["inputs"]) == 60

changed = {entry["destination"] for entry in manifest["inputs"]}
prior_preserved = {entry["destination"]: entry for entry in prior["inputs"] if entry["destination"] not in manifest["removed_main_assets"] and entry["destination"] not in changed}
current_preserved = {entry["destination"]: entry for entry in current["inputs"] if entry["destination"] not in changed}
assert prior_preserved == current_preserved, "non-DEPTH-01 integration inputs changed"
assert {entry["destination"] for entry in current["inputs"] if entry["destination"] in changed} == changed

for entry in manifest["inputs"]:
    if not args.integrated_only:
        assert digest(root.parent / entry["source"]) == entry["sha256"], entry["source"]
    assert digest(root / entry["destination"]) == entry["sha256"], entry["destination"]
    integrated = next(item for item in current["inputs"] if item["destination"] == entry["destination"])
    assert integrated["source"] == entry["source"]
    assert integrated.get("integrated_sha256", integrated["sha256"]) == entry["sha256"]
for old in manifest["removed_main_assets"]:
    assert not (root / old).exists(), old

html = (root / "web/index.html").read_text()
for entry in manifest["inputs"]:
    if entry["destination"].startswith("web/assets/"):
        assert "/" + entry["destination"].removeprefix("web/") in html
assert "same_origin(request, origin)" in (root / "api/ptbe/app.py").read_text()
assert "H01 migration preflight blocked:" in (root / "api/ptbe/db.py").read_text()
assert "001-011_verified" in (root / "api/entrypoint.py").read_text()
workflow = (root / ".github/workflows/v2-ci.yml").read_text()
assert 'printf \'DB_PASSWORD=%s\\n\' "$DB_PASSWORD" >> "$GITHUB_ENV"' in workflow
assert "python3 scripts/check_depth_01_inputs.py --integrated-only" in workflow
print("DEPTH-01 source and integrated input gate passed: 3 main assets, 57 preserved inputs")
