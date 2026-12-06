"""Guard the isolated author intake without changing the signed R10 candidates."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
r=Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser(); p.add_argument('--prepare',action='store_true'); p.add_argument('--integrated-only',action='store_true'); a=p.parse_args()
d=lambda p:sha256(p.read_bytes()).hexdigest()
prior=r/'integration-inputs-pre-author-r11.json'
assert len(json.loads(prior.read_text())['inputs'])==53
assert d(r/'api/postgres/007_personal_trees.sql')=='9ba7d73691d65b47f03a0326d021b411fe9a360de644db1101916f4154753bb4'
assert d(r/'api/postgres/008_personal_tree_shares.sql')=='55230d7ace332522614603461e41c566d4952563d3eb06143a1ca83a6a1deeba'
app=(r/'api/ptbe/app.py').read_text(); db=(r/'api/ptbe/db.py').read_text()
assert 'same_origin(request, origin)' in app and 'register_share_routes(app' in app
assert 'H01 migration preflight blocked:' in db
if a.prepare:
 assert d(prior)==d(r/'integration-inputs.json')
 print('Author R11 preparation: FULL 53-input baseline and 007/008 invariants passed')
 raise SystemExit(0)
m=json.loads((r/'share-author-r11-inputs.json').read_text())
assert m['base_commit']=='f379d63d4b67abd96d928d24aa774d170fe25c05'
assert m['prior_integrated_manifest_sha256']==d(prior)
assert m['be_handoff_sha256']=='5b45d958256fbe45f6edc84f91420b7b0c9434a0c208d308b4cc44e9a20deab4'
assert d(r/'api/postgres/009_share_receive_codes.sql')=='08e7475d9ec8f5c8d49abdc6cc610b812d87e59e747c97b30c6a9684b33a2af7'
for e in m['inputs']:
 if not a.integrated_only: assert d(r.parent/e['source'])==e['source_sha256'],e['source']
 assert d(r/e['destination'])==e['integrated_sha256'],e['destination']
for path,h in m['engineering_files'].items(): assert d(r/path)==h,path
for old in m['removed_main_assets']: assert not (r/old).exists(),old
html=(r/'web/index.html').read_text()
assert '/assets/index-BTb18lwm.js' in html and '/assets/index-Ds0L8rRP.css' in html
assert '001-009_verified' in (r/'api/entrypoint.py').read_text()
print('Author R11 frozen input and integration gate passed')
