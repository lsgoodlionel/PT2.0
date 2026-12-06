"""Verify the frozen MERGE-01A input set and keep mock assets out of web/.

Update the manifest deliberately when a reviewed module version is integrated.
"""

from hashlib import sha256
import json
from pathlib import Path


root = Path(__file__).resolve().parents[1]
manifest = json.loads((root / "integration-inputs.json").read_text())
for entry in manifest["inputs"]:
    path = root / entry["destination"]
    actual = sha256(path.read_bytes()).hexdigest()
    expected = entry.get("integrated_sha256", entry["sha256"])
    if actual != expected:
        raise SystemExit(f"Frozen input differs: {entry['destination']}")

for path in (root / "web" / "assets").glob("*.js"):
    text = path.read_text(errors="ignore")
    for marker in ("synthetic-fe-2026-12-04-v1", "synthetic-l1", "VITE_API_MODE=mock"):
        if marker in text:
            raise SystemExit(f"Mock marker in real Web asset: {path.name}")

print(f"Frozen inputs verified: {len(manifest['inputs'])} files; real Web assets have no mock markers")
