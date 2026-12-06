"""Verify the DEPTH-02 A BUDGET main Web replacement and its frozen W2 base."""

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


manifest = json.loads((root / "depth-02a-budget-inputs.json").read_text())
prior_path = root / "integration-inputs-pre-depth-02a-budget.json"
prior = json.loads(prior_path.read_text())
current = json.loads((root / "integration-inputs.json").read_text())
assert manifest["base_commit"] == "c4a84a9ed68410c9f218993deb466943390efea7"
assert digest(prior_path) == manifest["prior_integrated_manifest_sha256"]
assert digest(root / "depth-02a-focus-inputs.json") == manifest["prior_depth_02a_focus_manifest_sha256"]
assert digest(root / "w2-story-inputs.json") == "0f5d9b5f052e733319fcba9314571a96d07a370c9de9ac6902897b6afdedb150"
assert current["depth_02a_budget_intake_manifest_sha256"] == digest(root / "depth-02a-budget-inputs.json")
assert len(prior["inputs"]) == len(current["inputs"]) == 60

changed = {entry["destination"] for entry in manifest["inputs"]}
prior_preserved = {entry["destination"]: entry for entry in prior["inputs"] if entry["destination"] not in manifest["removed_main_assets"] and entry["destination"] not in changed}
current_preserved = {entry["destination"]: entry for entry in current["inputs"] if entry["destination"] not in changed}
assert prior_preserved == current_preserved, "non-DEPTH-02 A BUDGET integration inputs changed"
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
assert "python3 scripts/check_depth_02a_budget_inputs.py --integrated-only" in workflow
bundle = (root / "web/assets/index-CdPohn0b.js").read_text()
for marker in ("版本历史与恢复", "分享已保存版", "自动到期", "查看这一跳关系", "无法查看此内容", "当前资格无法查看", "手动读取当前概念"):
    assert marker in bundle, marker
print("DEPTH-02 A BUDGET source and integrated input gate passed: 3 main assets, 57 preserved inputs")
