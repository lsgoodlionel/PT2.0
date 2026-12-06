"""Verify signed FE share assets and integrated share backend."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
r=Path(__file__).resolve().parents[1]
p=argparse.ArgumentParser(); p.add_argument('--integrated-only',action='store_true'); a=p.parse_args()
d=lambda x:sha256(x.read_bytes()).hexdigest()
m=json.loads((r/'share-r10-full-inputs.json').read_text())
assert m['base_commit']=='d1a90b4c0dcc98968319522dab9579b5575fef5b'
assert d(r/'integration-inputs-pre-share-fe-r10.json')==m['prior_integrated_manifest_sha256']
for e in m['fe_asset_allowlist']:
 if not a.integrated_only: assert d(r.parent/e['source'])==e['sha256'],e['source']
 assert d(r/e['destination'])==e['sha256'],e['destination']
for old in m['removed_main_assets']:
 assert not (r/old).exists(),old
for rel,h in m['engineering_files'].items(): assert d(r/rel)==h,rel
html=(r/'web/index.html').read_text()
assert all('/assets/'+Path(e['destination']).name in html for e in m['fe_asset_allowlist'][1:])
assert d(r/'api/postgres/008_personal_tree_shares.sql')=='55230d7ace332522614603461e41c566d4952563d3eb06143a1ca83a6a1deeba'
assert d(r/'api/contracts/share-handoff-v1.json')=='ae914ec9f68355ec2f2b245ebd62f3ddba2eccd37d26d77febe80399750d73aa'
assert 'same_origin(request, origin)' in (r/'api/ptbe/app.py').read_text()
assert 'H01 migration preflight blocked:' in (r/'api/ptbe/db.py').read_text()
print('Share R10 FULL signed FE assets and 008 backend gate passed')
