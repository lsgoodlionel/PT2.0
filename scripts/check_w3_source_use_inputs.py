"""Verify the frozen source-use intake atop W3 storage 013."""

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


manifest = json.loads((root / "w3-source-use-inputs.json").read_text())
r14 = json.loads((root / "w3-source-origin-r14-inputs.json").read_text())
prior_path = root / "integration-inputs-pre-w3-source-use.json"
prior = json.loads(prior_path.read_text())
current = json.loads((root / "integration-inputs.json").read_text())
assert manifest["base_commit"] == "7f926d06d5316fa07ea05164cc27a68bcfd92245"
assert manifest["source_commit"] == "dc00fe3e6b37eadedbd9eca3f1e5b16e541e790c"
assert digest(prior_path) == manifest["prior_integrated_manifest_sha256"]
assert digest(root / "w3-storage-013-inputs.json") == manifest["prior_storage_manifest_sha256"]
assert current["w3_source_use_intake_manifest_sha256"] == digest(root / "w3-source-use-inputs.json")
assert len(prior["inputs"]) == 62 and len(current["inputs"]) == 65
assert len(manifest["inputs"]) == 4
assert r14["base_commit"] == "b71b5afc264bb0690c1ad67483f30f2cc09708ae"
assert r14["prior_source_use_manifest_sha256"] == digest(root / "w3-source-use-inputs.json")
assert r14["prior_integrated_manifest_sha256"] == digest(root / "integration-inputs-pre-r14.json")
assert current["w3_source_origin_r14_manifest_sha256"] == digest(root / "w3-source-origin-r14-inputs.json")
pre_r14 = json.loads((root / "integration-inputs-pre-r14.json").read_text())
assert len(pre_r14["inputs"]) == len(current["inputs"]) == 65
assert {item["destination"]: item for item in pre_r14["inputs"]
        if item["destination"] not in ("api/ptbe/app.py", "api/ptbe/ops_api.py")} == {
            item["destination"]: item for item in current["inputs"]
            if item["destination"] not in ("api/ptbe/app.py", "api/ptbe/ops_api.py")}
assert {entry["destination"] for entry in r14["changes"]} == {
    "api/ptbe/app.py", "api/ptbe/ops_api.py", "scripts/w3_source_use_same_origin_smoke.py"}
for entry in r14["changes"]:
    assert digest(root / entry["destination"]) == entry["sha256"]
changed = {entry["destination"] for entry in manifest["inputs"]}
old = {entry["destination"]: entry for entry in prior["inputs"]
       if entry["destination"] not in changed | {"api/ptbe/app.py"}}
new = {entry["destination"]: entry for entry in current["inputs"]
       if entry["destination"] not in changed | {"api/ptbe/app.py"}}
assert old == new and len(old) == 60, "non-source-use input changed"
for entry in manifest["inputs"]:
    if not args.integrated_only:
        assert digest(root.parent / entry["source"]) == entry["sha256"], entry["source"]
    integrated = next(item for item in current["inputs"] if item["destination"] == entry["destination"])
    assert integrated["source"] == entry["source"]
    expected = (next((change["sha256"] for change in r14["changes"]
                      if change["destination"] == entry["destination"]), entry["sha256"]))
    assert digest(root / entry["destination"]) == expected, entry["destination"]
    assert integrated.get("integrated_sha256", integrated["sha256"]) == expected

assert digest(root / "api/postgres/012_kb_release_evidence.sql") == manifest["migration_012_sha256"]
assert digest(root / "api/postgres/013_kb_vocabulary_identity.sql") == manifest["migration_013_sha256"]
assert not list((root / "api/postgres").glob("014_*.sql"))
assert "001-013_verified" in (root / "api/entrypoint.py").read_text()
ops = (root / "api/ptbe/ops_api.py").read_text()
assert "/source-use-decisions" in ops and "source_use_decisions" in ops
assert "same_origin(request, origin)" in (root / "api/ptbe/app.py").read_text()
assert "require_same_origin(request)" in ops
assert "assert_publishable" in (root / "api/ptbe/kb_staging.py").read_text()
print("W3 source-use R14 gate passed: 4 BE inputs, 63 prior inputs unchanged, 012/013 unchanged")
