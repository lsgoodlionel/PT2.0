"""Guard the frozen R12 base and eventual W2 story intake."""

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


prior = root / "integration-inputs-pre-w2-story.json"
prior_intake = root / "personal-r12-revision-inputs-pre-story.json"
assert digest(prior) == "b448bfa56732c74b90a88cc134f013d0f4299979bd87f1f98c8d827293a61c8b"
assert digest(prior_intake) == "454ddf0267a813e0bc3abd3a4bfbcc40991f2b7c52a544c5297dd94829f1f75a"
assert len(json.loads(prior.read_text())["inputs"]) == 60
for name, expected in {
    "007_personal_trees.sql": "9ba7d73691d65b47f03a0326d021b411fe9a360de644db1101916f4154753bb4",
    "008_personal_tree_shares.sql": "55230d7ace332522614603461e41c566d4952563d3eb06143a1ca83a6a1deeba",
    "009_share_receive_codes.sql": "08e7475d9ec8f5c8d49abdc6cc610b812d87e59e747c97b30c6a9684b33a2af7",
    "010_personal_tree_revision_metadata.sql": "f3af7d70a7fac94eb4bb6665d68b02c202683393f7deed87cdfa0b8a1768f1d7",
    "011_share_term_and_copy_provenance.sql": "ab1191aa5287e5871792946eb1f236f786d19c4b4f38df88b3d6311df14611a1",
}.items():
    assert digest(root / "api/postgres" / name) == expected, name
assert "same_origin(request, origin)" in (root / "api/ptbe/app.py").read_text()
assert "H01 migration preflight blocked:" in (root / "api/ptbe/db.py").read_text()

if args.prepare:
    assert digest(root / "integration-inputs.json") == digest(prior)
    assert digest(root / "personal-r12-revision-inputs.json") == digest(prior_intake)
    print("W2 story preparation: 60-input R12 base and 007–011 invariants passed")
    raise SystemExit(0)

manifest = json.loads((root / "w2-story-inputs.json").read_text())
assert manifest["base_commit"] == "8ac659cdda9a2739640e875664db81cdde9d03f5"
assert manifest["prior_integrated_manifest_sha256"] == digest(prior)
assert manifest["prior_r12_revision_manifest_sha256"] == digest(prior_intake)
assert manifest["be_support_constraints_source"] == "BE-CROSS-LAYER/contracts/story_constraints_v1.json"
assert manifest["be_support_constraints_sha256"] == "a199a7c2ac184549d3ff947540b687d9e792ad5e01532a52c2ba8fb56d820b3b"
if not args.integrated_only:
    assert digest(root.parent / manifest["be_support_constraints_source"]) == manifest["be_support_constraints_sha256"]
assert len(manifest["inputs"]) >= 3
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
print("W2 story source and integrated input gate passed")
