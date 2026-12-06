"""Check frozen 012/013 storage inputs against the 011 integration baseline."""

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


manifest = json.loads((root / "w3-storage-013-inputs.json").read_text())
prior_path = root / "integration-inputs-pre-w3-storage.json"
prior = json.loads(prior_path.read_text())
current = json.loads((root / "integration-inputs.json").read_text())
assert manifest["base_commit"] == "b608da06741b3f1ae980c87f12a785acf50f5279"
assert digest(prior_path) == manifest["prior_integrated_manifest_sha256"]
assert digest(root / "w2-story-inputs.json") == prior["w2_story_intake_manifest_sha256"]
assert current["w3_storage_013_intake_manifest_sha256"] == digest(root / "w3-storage-013-inputs.json")
assert len(prior["inputs"]) == 60 and len(current["inputs"]) == 62
assert len(manifest["inputs"]) == 3
if not args.integrated_only:
    assert digest(root.parent / manifest["source_evidence_manifest"]) == manifest["source_evidence_manifest_sha256"]

changed = {entry["destination"] for entry in manifest["inputs"]}
old = {entry["destination"]: entry for entry in prior["inputs"] if entry["destination"] not in changed}
new = {entry["destination"]: entry for entry in current["inputs"] if entry["destination"] not in changed}
assert old == new and len(old) == 59, "unrelated integration input changed"
for entry in manifest["inputs"]:
    if not args.integrated_only:
        assert digest(root.parent / entry["source"]) == entry["sha256"], entry["source"]
    assert digest(root / entry["destination"]) == entry["sha256"], entry["destination"]
    integrated = next(item for item in current["inputs"] if item["destination"] == entry["destination"])
    assert integrated["source"] == entry["source"]
    assert integrated.get("integrated_sha256", integrated["sha256"]) == entry["sha256"]

assert digest(root / "api/entrypoint.py") == manifest["integrated_entrypoint_sha256"]
entrypoint = (root / "api/entrypoint.py").read_text()
assert '"012_kb_release_evidence": "012_kb_release_evidence.sql"' in entrypoint
assert '"013_kb_vocabulary_identity": "013_kb_vocabulary_identity.sql"' in entrypoint
assert '"migration_state": "001-013_verified" if ready' in entrypoint
assert not list((root / "api/postgres").glob("014_*.sql"))
assert "same_origin(request, origin)" in (root / "api/ptbe/app.py").read_text()
assert "H01 migration preflight blocked:" in (root / "api/ptbe/db.py").read_text()
assert "assert_publishable" in (root / "api/ptbe/kb_staging.py").read_text()
print("W3 012/013 input gate passed: 3 BE inputs, 59 preserved, no 014")
