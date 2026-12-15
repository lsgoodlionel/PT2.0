"""Check the extracted default Web entry and its pinned assets."""
import hashlib
import json
from pathlib import Path
import re

root = Path(__file__).resolve().parents[1]
manifest = json.loads((root / "docs/k3-default-web-assets.json").read_text())
html = (root / "web/index.html").read_text()
references = set(re.findall(r'(?:src|href)="(/assets/[^"]+)"', html))
assert references and references == set(manifest["html_references"])
assert set(manifest["files"]) == {"web/index.html", *("web" + ref for ref in references)}
for name, digest in manifest["files"].items():
    assert hashlib.sha256((root / name).read_bytes()).hexdigest() == digest, name
print("K3 default Web entry and exact pinned assets verified")
