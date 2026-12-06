"""Verify fixed BE recovery intake, migration 015 and guarded proxy topology."""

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


allow = json.loads((root / "account-recovery-http-r16-inputs.json").read_text())
prior_path = root / "integration-inputs-pre-account-r16.json"
prior = json.loads(prior_path.read_text())
full = json.loads((root / "integration-inputs.json").read_text())
assert allow["base_commit"] == "b27acfbb75e659f62fcfb15df50811dafcd9c984"
assert allow["be_commit"] == "6cc0524daca5c8543719eba5a90950c1cae14ab2"
assert allow["prior_integrated_manifest_sha256"] == full["prior_integrated_manifest_sha256"] == digest(prior_path)
assert full["account_recovery_r16_manifest_sha256"] == digest(root / "account-recovery-http-r16-inputs.json")
assert len(prior["inputs"]) == 76 and len(allow["changes"]) == 14
assert len(full["inputs"]) == 85
assert allow["migration_order"] == ["012_kb_release_evidence", "013_kb_vocabulary_identity",
                                     "014_source_rights_entities", "015_account_recovery"]
assert allow["publication_enabled"] is False
assert allow["recovery_candidate_default_off"] is True
assert allow["trusted_proxy_required_for_release"] is True
assert digest(root / "api/contracts/account-recovery-v2-r16.json") == allow["be_machine_contract_sha256"]

old = {item["destination"]: item for item in prior["inputs"]}
current = {item["destination"]: item for item in full["inputs"]}
changed = {item["destination"]: item for item in allow["changes"]}
assert len(old) == 76 and len(current) == 85 and len(changed) == 14
assert all(current[name] == item for name, item in old.items() if name not in changed)
assert set(current) - set(old) == set(changed) - set(old)
for name, item in changed.items():
    assert digest(root / name) == item["integrated_sha256"], name
    assert (root / name).stat().st_size == item["integrated_bytes"]
    if item["source"].startswith("BE-") and not args.integrated_only:
        assert digest(root.parent / item["source"]) == item["source_sha256"]
    assert current[name].get("integrated_sha256", current[name]["sha256"]) == item["integrated_sha256"]

source = json.loads((root / "w3-source-use-inputs.json").read_text())
assert digest(root / "api/postgres/012_kb_release_evidence.sql") == source["migration_012_sha256"]
assert digest(root / "api/postgres/013_kb_vocabulary_identity.sql") == source["migration_013_sha256"]
assert digest(root / "api/postgres/014_source_rights_entities.sql") == digest(root / "api/candidate/source_rights_storage.sql")
assert digest(root / "api/postgres/015_account_recovery.sql") == digest(root / "api/candidate/account_recovery_storage.sql")
assert len(list((root / "api/postgres").glob("015_*.sql"))) == 1
assert not list((root / "api/postgres").glob("016_*.sql"))
entrypoint = (root / "api/entrypoint.py").read_text()
assert '"015_account_recovery": "015_account_recovery.sql"' in entrypoint
assert '"migration_state": "001-015_verified" if ready' in entrypoint
app = (root / "api/ptbe/app.py").read_text()
assert 'os.environ.get("PTBE_SOURCE_READ_CANDIDATE") == "1"' in app
assert 'os.environ.get("PTBE_RECOVERY_CANDIDATE") == "1"' in app
assert "assert_publishable" in (root / "api/ptbe/kb_staging.py").read_text()
compose = (root / "compose.yaml").read_text()
assert '"--forwarded-allow-ips=${PTBE_TRUSTED_PROXY_CIDR:-127.0.0.1}"' in compose
assert '    expose: ["8000"]' in compose
assert '    networks: [internal, proxy]' in compose
assert '    networks: [proxy, ingress]' in compose
assert '127.0.0.1:${API_PORT' not in compose
assert 'proxy_set_header X-Forwarded-For $remote_addr;' in (root / "docker/nginx.conf").read_text()
workflow = (root / ".github/workflows/v2-ci.yml").read_text()
assert "python3 scripts/check_account_recovery_http_r16_inputs.py --integrated-only" in workflow
print("R16 recovery HTTP intake passed: 14 changes, 71 prior inputs unchanged, 015 separate, proxy restricted")
