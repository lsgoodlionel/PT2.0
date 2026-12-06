"""Guard the R12 intake and the frozen author/009 base."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
r=Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser(); p.add_argument('--prepare',action='store_true'); p.add_argument('--integrated-only',action='store_true'); a=p.parse_args()
d=lambda p:sha256(p.read_bytes()).hexdigest()
prior=r/'integration-inputs-pre-personal-r12.json'
assert len(json.loads(prior.read_text())['inputs'])==56
expected={'007_personal_trees.sql':'9ba7d73691d65b47f03a0326d021b411fe9a360de644db1101916f4154753bb4','008_personal_tree_shares.sql':'55230d7ace332522614603461e41c566d4952563d3eb06143a1ca83a6a1deeba','009_share_receive_codes.sql':'08e7475d9ec8f5c8d49abdc6cc610b812d87e59e747c97b30c6a9684b33a2af7'}
for f,h in expected.items(): assert d(r/'api/postgres'/f)==h,f
assert 'same_origin(request, origin)' in (r/'api/ptbe/app.py').read_text()
assert 'H01 migration preflight blocked:' in (r/'api/ptbe/db.py').read_text()
assert 'register_share_routes(app' in (r/'api/ptbe/app.py').read_text()
if a.prepare:
 assert d(prior)==d(r/'integration-inputs.json')
 print('R12 preparation: author 56-input base and 007–009 invariants passed')
 raise SystemExit(0)
m=json.loads((r/'personal-r12-inputs.json').read_text())
assert m['base_commit']=='cfab32020300e746affad2b6036b7c2f7f71fa77'
assert m['prior_integrated_manifest_sha256']==d(prior)
assert m['be_handoff_sha256']=='650f6d6a85d080b9b8fc3f552954a46ddf251de16e8db8990fd2ba872f7f6195'
assert d(r/'api/postgres/010_personal_tree_revision_metadata.sql')=='f3af7d70a7fac94eb4bb6665d68b02c202683393f7deed87cdfa0b8a1768f1d7'
assert d(r/'api/postgres/011_share_term_and_copy_provenance.sql')=='ab1191aa5287e5871792946eb1f236f786d19c4b4f38df88b3d6311df14611a1'
for e in m['inputs']:
 if not a.integrated_only: assert d(r.parent/e['source'])==e['source_sha256'],e['source']
 assert d(r/e['destination'])==e['integrated_sha256'],e['destination']
for path,h in m['engineering_files'].items(): assert d(r/path)==h,path
for old in m['removed_main_assets']: assert not (r/old).exists(),old
html=(r/'web/index.html').read_text()
assert '/assets/index-CJEjZWO6.js' in html and '/assets/index-BVzZw83x.css' in html
assert '001-011_verified' in (r/'api/entrypoint.py').read_text()
assert 'SELECT expires_at FROM personal_tree_shares' in (r/'api/entrypoint.py').read_text()
print('R12 frozen source and integrated input gate passed')
