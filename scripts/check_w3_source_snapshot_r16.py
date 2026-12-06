"""Check the R16 isolated source snapshot archive against both frozen lists."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--source-check", action="store_true",
                    help="also compare the BE handoff directories beside this worktree")
args = parser.parse_args()


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


allow = json.loads((root / "w3-source-snapshot-r16-inputs.json").read_text())
full = json.loads((root / "w3-source-snapshot-r16-full.json").read_text())
prior_path = root / "integration-inputs.json"
prior = json.loads(prior_path.read_text())
assert allow["base_commit"] == full["base_commit"] == "456a9426a982418ae252812e233989cc2a61dc91"
assert allow["formal_eng_commit_at_freeze"] == "cae9ff43b967ee34f6030f5960bcbe8932ff937d"
assert allow["prior_integrated_manifest_sha256"] == full["prior_integrated_manifest_sha256"] == digest(prior_path)
assert full["archive_intake_manifest_sha256"] == digest(root / "w3-source-snapshot-r16-inputs.json")
assert allow["scope"] == "synthetic_read_only_archive"
assert allow["publication_enabled"] is False and allow["numbered_migration_added"] is False
assert len(prior["inputs"]) == 65 and len(allow["inputs"]) == 8
assert full["inputs"] == prior["inputs"] + allow["inputs"]
assert len(full["inputs"]) == 73
assert len({entry["destination"] for entry in full["inputs"]}) == 73
assert all(entry["destination"].startswith("source_snapshot/") for entry in allow["inputs"])

for entry in full["inputs"]:
    path = root / entry["destination"]
    assert path.is_file(), entry["destination"]
    assert digest(path) == entry.get("integrated_sha256", entry["sha256"]), entry["destination"]
    if entry in allow["inputs"]:
        assert path.stat().st_size == entry["bytes"], entry["destination"]
        if args.source_check:
            assert digest(root.parent / entry["source"]) == entry["sha256"], entry["source"]

assert digest(root / "source_snapshot/qa-snapshot-input-v1.json") == allow["be_qa_snapshot_input_sha256"]
handoff = json.loads((root / "source_snapshot/qa-snapshot-input-v1.json").read_text())
assert handoff["base"]["formal_migration_last"] == "011"
assert handoff["base"]["candidate_migration_last"] == "013"
assert handoff["base"]["publication_enabled"] is False
source_manifest = json.loads((root / "w3-source-use-inputs.json").read_text())
assert digest(root / "api/postgres/012_kb_release_evidence.sql") == source_manifest["migration_012_sha256"]
assert digest(root / "api/postgres/013_kb_vocabulary_identity.sql") == source_manifest["migration_013_sha256"]
assert not list((root / "api/postgres").glob("014_*.sql"))
assert "assert_publishable" in (root / "api/ptbe/kb_staging.py").read_text()
print("R16 source snapshot archive verified: 8 new files, 65 prior inputs unchanged, no migration 014")
