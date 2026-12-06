"""Check the formal A11Y and G01 016 inputs of the isolated linear candidate."""

from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(message)


gate = json.loads((ROOT / "r16-linear-011-016-inputs.json").read_text())
manifest = json.loads((ROOT / "integration-inputs.json").read_text())
require(digest(ROOT / "integration-inputs.json") == gate["combined_manifest_sha256"], "combined manifest changed")
require(digest(ROOT / "depth-02a-a11y-inputs.json") == gate["formal_a11y_manifest_sha256"], "formal FE history changed")
require(digest(ROOT / "g01-r02-readiness-r16-inputs.json") == gate["g01_r02_manifest_sha256"], "G01 history changed")
require(manifest["formal_base_commit"] == gate["formal_base_commit"], "formal base changed")
require(manifest["g01_source_commit"] == gate["g01_source_commit"], "G01 source changed")
inputs = manifest["inputs"]
require(len(inputs) == gate["expected_input_count"], "input count changed")
paths = [item["destination"] for item in inputs]
require(len(paths) == len(set(paths)), "duplicate destination")
for item in inputs:
    path = ROOT / item["destination"]
    require(path.is_file() and digest(path) == item.get("integrated_sha256", item["sha256"]),
            f"input changed: {item['destination']}")
for name, expected in gate["formal_main_assets"].items():
    require(digest(ROOT / name) == expected, f"formal main asset changed: {name}")
html = (ROOT / "web/index.html").read_text()
require("/assets/index-q9SEP1nk.js" in html and "/assets/index-DewAbsni.css" in html,
        "formal main asset references changed")
require(not (ROOT / "web/assets/index-C_C-YWty.js").exists(), "retired main JS remains")
for name, expected in gate["migration_sha256"].items():
    require(digest(ROOT / "api/postgres" / name) == expected, f"migration changed: {name}")
require(digest(ROOT / "api/sqlite/016_g01_review_audit.sql") == gate["sqlite_016_sha256"],
        "SQLite 016 changed")
compose = (ROOT / "compose.yaml").read_text()
require("PTBE_RECOVERY_CANDIDATE" not in compose, "recovery enabled in default Compose")
require("PTBE_R02_READINESS_CANDIDATE" not in compose, "R02 readiness enabled in default Compose")
require("PTBE_G01_WRITE_CANDIDATE" not in compose, "G01 writes enabled in default Compose")
require("FULL_APP_MATRIX_SIGNED = False" in (ROOT / "api/r02_readiness.py").read_text(),
        "partial readiness promoted")
workflow = (ROOT / ".github/workflows/v2-ci.yml").read_text()
for line in (
    "python3 scripts/check_r16_linear_inputs.py",
    "python3 scripts/smoke.py",
    "python3 scripts/h_preview_smoke.py",
    "python3 scripts/session_read_smoke.py",
    "python3 scripts/world_r8_pg_smoke.py",
    "python3 scripts/world_r9_anchor_pg_smoke.py",
    "python3 scripts/auth_smoke.py",
    "python3 scripts/w2_personal_same_origin_smoke.py",
    "python3 scripts/h01_activation_smoke.py",
    "python3 scripts/h02_export_isolated_pg.py",
    "scripts/w3_source_use_smoke.py",
    "python3 scripts/w3_source_use_same_origin_smoke.py",
    'printf \'DB_PASSWORD=%s\\n\' "$DB_PASSWORD" >> "$GITHUB_ENV"',
    "docker compose down -v --remove-orphans",
):
    require(line in workflow, f"CI stage changed: {line}")
print(f"R16 linear inputs verified: {len(inputs)} files, 001-016 and formal A11Y assets")
