"""Read-only source and integration gate for the W1-H preview candidate."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKSPACES = ROOT.parent


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def require_hash(path, expected):
    if not path.is_file() or digest(path) != expected:
        raise SystemExit(f"Pinned input differs or is missing: {path.name}")


parser = argparse.ArgumentParser()
parser.add_argument("--require-integrated", action="store_true")
parser.add_argument("--be-only", action="store_true",
                    help="Verify the accepted BE handoff while FE remains pending")
args = parser.parse_args()
if args.be_only and args.require_integrated:
    parser.error("--be-only and --require-integrated are incompatible")
manifest = json.loads((ROOT / "h-candidate-inputs.json").read_text())
assert manifest["schema_version"] == 1
assert manifest["base_commit"] == "85378e65cf6003f1b5456bbed20b036b4850f5d7"
require_hash(ROOT / "integration-inputs-base.json",
             manifest["base_integration_inputs_sha256"])

be_root = WORKSPACES / "BE"
fe_root = WORKSPACES / "FE"
handoff_ref = manifest["be_handoff"]
handoff_path = be_root / handoff_ref["path"]
require_hash(handoff_path, handoff_ref["sha256"])
handoff = json.loads(handoff_path.read_text())
assert len(handoff["files_sha256"]) == handoff_ref["file_count"]
assert len(handoff["ops_paths"]) == handoff_ref["route_count"]
assert handoff["migration_order"] == handoff_ref["migration_order"]
for relative, expected in handoff["files_sha256"].items():
    require_hash(be_root / relative, expected)

for entry in manifest["allowlist"]:
    if args.be_only and entry["role"] == "FE":
        continue
    source_root = be_root if entry["role"] == "BE" else fe_root
    require_hash(source_root / entry["source"], entry["sha256"])
    if entry["role"] == "BE":
        assert handoff["files_sha256"][entry["source"]] == entry["sha256"]
    if args.require_integrated:
        require_hash(ROOT / entry["destination"], entry["sha256"])

for relative in ("schema_v1.sql", "002_concept_type.sql", "003_kb_staging.sql",
                 "004_kb_package_reviews.sql"):
    require_hash(ROOT / "api" / "postgres" / relative,
                 handoff["files_sha256"]["postgres/" + relative])

integrated_app = (ROOT / "api" / "ptbe" / "app.py").read_text()
if "same_origin(request, origin)" not in integrated_app or "register_ops_routes" not in integrated_app:
    raise SystemExit("Integrated login and ops registration must be preserved")
if args.require_integrated and manifest["state"] != "integrated":
    raise SystemExit("Candidate is not signed off for integration")
print(f"W1-H source gate passed: {len(handoff['files_sha256'])} BE files, "
      f"{len(manifest['allowlist'])} allowlisted inputs; "
      f"scope={'BE' if args.be_only else 'BE+FE'}; state={manifest['state']}")
