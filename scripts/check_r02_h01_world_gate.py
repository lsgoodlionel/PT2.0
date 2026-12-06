"""Check fixed R02 H01/world evidence without changing the active CI gate."""
import hashlib
import json
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[1]
manifest = json.loads((root / 'r02-h01-world-inputs.json').read_text())
base = manifest['base_commit']
assert base == 'cf17522a4748b5ca5e0b1866c77388debedfabf3'
for relative, expected in manifest['files'].items():
    assert hashlib.sha256((root / relative).read_bytes()).hexdigest() == expected, relative

routes = json.loads((root / 'scripts/r02_h01_world_routes.json').read_text())
assert (routes['uncovered_total'], routes['h01'], routes['world_read'],
        routes['remaining_after_selected_routes']) == (44, 2, 8, 34)
assert sum(route['selected_for_probe'] for route in routes['routes']) == 10
assert 'FULL_APP_MATRIX_SIGNED = False' in (root / 'api/r02_readiness.py').read_text()
assert 'PTBE_R02_READINESS_CANDIDATE' not in (root / 'compose.yaml').read_text()

changed = subprocess.check_output(
    ['git', 'diff', '--name-only', base, 'HEAD'], cwd=root, text=True).splitlines()
allowed = set(manifest['files']) | {'r02-h01-world-inputs.json', 'README.md',
                                   'scripts/check_r02_h01_world_gate.py'}
assert set(changed) <= allowed, sorted(set(changed) - allowed)
assert set(changed) == allowed, sorted(allowed - set(changed))
print('R02 H01/world gate passed: 44 inventory, 10 selected, 34 pending, product/CI/001-016 unchanged')
