"""Check the frozen R12 base and, after FE handoff, the revision intake."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--prepare", action="store_true")
parser.add_argument("--integrated-only", action="store_true")
args = parser.parse_args()


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


old_inputs = root / "integration-inputs-pre-personal-r12-revision.json"
old_intake = root / "personal-r12-inputs-pre-revision.json"
assert digest(old_inputs) == "987e847a3068e856179f7ad88ec1bdcd2034f3f509aaf8b9e843c6a73db68399"
assert digest(old_intake) == "30e5c115d70a8fc188542e9593d172da6d5e85227df20bbf857f97a3ed135fa6"
assert len(json.loads(old_inputs.read_text())["inputs"]) == 60
assert digest(root / "api/contracts/r12-handoff-v1.json") == "650f6d6a85d080b9b8fc3f552954a46ddf251de16e8db8990fd2ba872f7f6195"
assert digest(root / "api/postgres/010_personal_tree_revision_metadata.sql") == "f3af7d70a7fac94eb4bb6665d68b02c202683393f7deed87cdfa0b8a1768f1d7"
assert digest(root / "api/postgres/011_share_term_and_copy_provenance.sql") == "ab1191aa5287e5871792946eb1f236f786d19c4b4f38df88b3d6311df14611a1"

if args.prepare:
    assert digest(root / "integration-inputs.json") == digest(old_inputs)
    assert digest(root / "personal-r12-inputs.json") == digest(old_intake)
    print("R12 revision preparation: frozen 60-input base and BE 010/011 passed")
    raise SystemExit(0)

manifest = json.loads((root / "personal-r12-revision-inputs.json").read_text())
assert manifest["base_commit"] == "e4b1b6453a3deb5a1a5178b3198bbb27a89fcfe2"
assert manifest["prior_integrated_manifest_sha256"] == digest(old_inputs)
assert manifest["prior_r12_manifest_sha256"] == digest(old_intake)
assert manifest["be_handoff_sha256"] == digest(root / "api/contracts/r12-handoff-v1.json")
assert len(manifest["inputs"]) == 3
for entry in manifest["inputs"]:
    if not args.integrated_only:
        assert digest(root.parent / entry["source"]) == entry["source_sha256"], entry["source"]
    assert digest(root / entry["destination"]) == entry["integrated_sha256"], entry["destination"]
for old in manifest["removed_main_assets"]:
    assert not (root / old).exists(), old
html = (root / "web/index.html").read_text()
for entry in manifest["inputs"]:
    if entry["destination"].startswith("web/assets/"):
        assert "/" + entry["destination"].removeprefix("web/") in html
assert "001-011_verified" in (root / "api/entrypoint.py").read_text()
print("R12 revision source and integrated input gate passed")
