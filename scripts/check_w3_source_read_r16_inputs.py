"""Verify fixed BE source-read intake and 014 engineering integration."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--integrated-only", action="store_true")
args = parser.parse_args()


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


allow = json.loads((root / "w3-source-read-r16-inputs.json").read_text())
prior_path = root / "integration-inputs-pre-source-read-r16.json"
prior = json.loads(prior_path.read_text())
full = json.loads((root / "integration-inputs.json").read_text())
assert allow["base_commit"] == "6110734e916b52541ae7f471912cf1aaa9a1c07b"
assert allow["be_commit"] == "2058aa078dd0702e191fe2385693b489369383f5"
assert allow["prior_integrated_manifest_sha256"] == full["prior_integrated_manifest_sha256"] == digest(prior_path)
assert full["w3_source_read_r16_manifest_sha256"] == digest(root / "w3-source-read-r16-inputs.json")
assert len(prior["inputs"]) == 65 and len(allow["changes"]) == 13
assert len(full["inputs"]) == 76
assert allow["migration_order"] == ["012_kb_release_evidence", "013_kb_vocabulary_identity",
                                     "014_source_rights_entities"]
assert allow["account_recovery_next"] == "015_separate_after_source"
assert allow["publication_enabled"] is False
assert digest(root / "api/contracts/source-use-read-r16.json") == allow["be_machine_contract_sha256"]

old = {item["destination"]: item for item in prior["inputs"]}
current = {item["destination"]: item for item in full["inputs"]}
changed = {item["destination"]: item for item in allow["changes"]}
assert len(old) == 65 and len(current) == 76 and len(changed) == 13
assert all(current[name] == item for name, item in old.items() if name not in changed)
assert set(current) - set(old) == set(changed) - set(old)
for name, item in changed.items():
    assert digest(root / name) == item["integrated_sha256"], name
    assert (root / name).stat().st_size == item["integrated_bytes"], name
    if item["source"].startswith("BE-") and not args.integrated_only:
        source = root.parent / item["source"]
        assert digest(source) == item["source_sha256"], item["source"]
    assert current[name].get("integrated_sha256", current[name]["sha256"]) == item["integrated_sha256"]

storage = json.loads((root / "w3-source-use-inputs.json").read_text())
assert digest(root / "api/postgres/012_kb_release_evidence.sql") == storage["migration_012_sha256"]
assert digest(root / "api/postgres/013_kb_vocabulary_identity.sql") == storage["migration_013_sha256"]
assert digest(root / "api/postgres/014_source_rights_entities.sql") == digest(root / "api/candidate/source_rights_storage.sql")
assert len(list((root / "api/postgres").glob("014_*.sql"))) == 1
assert not list((root / "api/postgres").glob("015_*.sql"))
assert '"014_source_rights_entities": "014_source_rights_entities.sql"' in (root / "api/entrypoint.py").read_text()
assert '"migration_state": "001-014_verified" if ready' in (root / "api/entrypoint.py").read_text()
app = (root / "api/ptbe/app.py").read_text()
assert 'os.environ.get("PTBE_SOURCE_READ_CANDIDATE") == "1"' in app
assert "assert_publishable" in (root / "api/ptbe/kb_staging.py").read_text()
workflow = (root / ".github/workflows/v2-ci.yml").read_text()
assert "python3 scripts/check_w3_source_read_r16_inputs.py --integrated-only" in workflow
print("W3 source read R16 intake passed: 13 changes, 63 prior inputs unchanged, 012/013 fixed, 014 source only")
