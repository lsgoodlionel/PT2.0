"""Verify the frozen share source and the local 008 integration boundary."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

root=Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser()
p.add_argument('--integrated-only',action='store_true')
a=p.parse_args()
digest=lambda path: sha256(path.read_bytes()).hexdigest()
manifest=json.loads((root/'share-r10-inputs.json').read_text())
prior=root/'integration-inputs-pre-share-r10.json'
assert manifest['base_commit']=='0dd445898c5258ef3aab9081740d6808df65c03c'
assert manifest['prior_integrated_manifest_sha256']==digest(prior)
assert manifest['be_handoff_sha256']=='ae914ec9f68355ec2f2b245ebd62f3ddba2eccd37d26d77febe80399750d73aa'
for entry in manifest['inputs']:
    if not a.integrated_only:
        assert digest(root.parent/entry['source'])==entry['source_sha256'],entry['source']
    assert digest(root/entry['destination'])==entry['integrated_sha256'],entry['destination']
for rel, expected in manifest['engineering_files'].items():
    assert digest(root/rel)==expected,rel
assert digest(root/'api/postgres/007_personal_trees.sql')=='9ba7d73691d65b47f03a0326d021b411fe9a360de644db1101916f4154753bb4'
app=(root/'api/ptbe/app.py').read_text()
db=(root/'api/ptbe/db.py').read_text()
assert 'same_origin(request, origin)' in app and 'register_share_routes(app' in app
assert 'H01 migration preflight blocked:' in db
assert '001-008_verified' in (root/'api/entrypoint.py').read_text()
print('Share R10 integrated 008 source and engineering boundary passed')
