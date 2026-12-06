"""Stage frozen C2 packages in this isolated PG project and read through nginx.

Run once on a fresh pt2_c2_r4 database. Synthetic credentials stay in memory.
"""

import argparse
from http.cookiejar import CookieJar
import json
from pathlib import Path
import secrets
import subprocess
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen
from urllib.parse import quote


ROOT = Path(__file__).resolve().parents[1]
PT2 = ROOT.parents[1]
BASE = PT2 / "交付/W1/KB-候选包-v0.3"
LEGACY = PT2 / "交付/W1/KB-C2-PREFLIGHT/candidate"
DERIVED = PT2 / "交付/W1/KB-C2-POSTGRES/derived-candidate"
parser = argparse.ArgumentParser()
parser.add_argument("--project", default="pt2_c2_r4")
parser.add_argument("--web-port", default="20081")
args = parser.parse_args()
WEB = "http://127.0.0.1:" + args.web_port


def docker(*args, input=None):
    return subprocess.check_output(["docker", *args], input=input, text=True).strip()


config = json.loads(docker("compose", "config", "--format", "json"))
assert config["name"] == args.project and args.project in {"pt2_c2_r4", "pt2_w2_r5", "pt2_r6_eng", "pt2_world_r7", "pt2_world_r8", "pt2_world_r9"}, "isolated project required"
assert str(config["services"]["web"]["ports"][0]["published"]) == args.web_port
container = docker("compose", "ps", "-q", "api")
assert container
for source, name in ((BASE, "c2-base"), (LEGACY, "c2-legacy"), (DERIVED, "c2-derived")):
    docker("cp", str(source), f"{container}:/tmp/{name}")

token = secrets.token_hex(8)
email = "eng-c2-" + token + "@example.invalid"
password = secrets.token_urlsafe(24)
seed = f"EMAIL={email!r}\nPASSWORD={password!r}\n" + '''
import json, shutil, tempfile
from pathlib import Path
from datetime import datetime, timezone
from api.entrypoint import app
from ptbe.kb_staging import PackageRejected, assert_publishable, stage
from ptbe.kb_preview import preview_staged

db = app.state.database
assert db.postgres
base, legacy, derived = (Path('/tmp/c2-'+name) for name in ('base','legacy','derived'))
def counts():
    with db.connection() as conn:
        return {name: conn.execute(f'SELECT count(*) AS n FROM {name}').fetchone()['n']
                for name in ('categories','concepts','concept_placements','relations','sources',
                             'revisions','outbox','review_decisions','kb_staging_packages','kb_staging_records')}
assert all(value == 0 for value in counts().values()), 'fresh isolated database required'
before = counts()
try:
    stage(db, derived)
except PackageRejected as exc:
    assert str(exc) == 'baseline_missing'
else:
    raise AssertionError('missing baseline accepted')
assert counts() == before
assert stage(db, base)['created'] and stage(db, legacy)['created'] and stage(db, derived)['created']
assert not stage(db, derived)['created']
with tempfile.TemporaryDirectory() as temp:
    for case, edits, expected in (
        ('wrong-version', {'base_package_version':'wrong-candidate'}, 'baseline_version_conflict'),
        ('wrong-digest', {'base_digest_sha256':'0'*64}, 'baseline_digest_conflict'),
        ('wrong-id', {'base_package_id':'missing-base'}, 'baseline_missing'),
        ('self-reference', {'base_package_id':'syn.c2.self-reference'}, 'baseline_self_reference')):
        path = Path(temp)/case
        shutil.copytree(derived, path)
        manifest_path = path/'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['package_id'] = 'syn.c2.' + case
        manifest.update(edits)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True)+'\\n')
        prior = counts()
        try:
            stage(db, path)
        except PackageRejected as exc:
            assert str(exc) == expected, (case, str(exc))
        else:
            raise AssertionError(case+' accepted')
        assert counts() == prior, case
manifest = json.loads((derived/'manifest.json').read_text())
preview = preview_staged(db, manifest['package_id'])
assert preview['lineage_verified'] and preview['can_compare']
assert preview['changes']['placements']['added'] == ['c.hot.rolling|kb.s09.05','c.slab|kb.s05.02']
assert len(preview['source_license_assessments']) == 14
assert all(item['status'] == 'unresolved' for item in preview['source_license_assessments'])
assert not preview['publishable']
try:
    assert_publishable(db, manifest['package_id'])
except PackageRejected as exc:
    assert str(exc) == 'server_package_reviews_missing_publication_blocked'
else:
    raise AssertionError('unreviewed package publishable')
actor_id = EMAIL.split('@')[0]
db.add_password_account(actor_id, EMAIL, PASSWORD, 1)
with db.transaction() as conn:
    conn.execute('UPDATE accounts SET email_verified_at=? WHERE actor_id=?',
                 (datetime.now(timezone.utc).isoformat(), actor_id))
db.grant_role(actor_id, 'knowledge_editor', '*')
print(json.dumps({'counts':counts(),'lineage_verified':True,'placements_added':2,
                  'license_unresolved':14,'negative_cases':5,'publishable':False}))
'''
seed_result = json.loads(docker("compose", "exec", "-T", "api", "python", "-", input=seed))
assert seed_result["lineage_verified"] and seed_result["negative_cases"] == 5

derived_id = json.loads((DERIVED / "manifest.json").read_text())["package_id"]
legacy_id = json.loads((LEGACY / "manifest.json").read_text())["package_id"]
base_id = json.loads((BASE / "manifest.json").read_text())["package_id"]
path = "/api/v1/ops/kb/packages/" + quote(derived_id, safe="") + "/preview"

try:
    urlopen(WEB + path, timeout=5)
except HTTPError as exc:
    assert exc.code == 401
else:
    raise AssertionError("anonymous preview accepted")

opener = build_opener(HTTPCookieProcessor(CookieJar()))
login = Request(WEB + "/api/v1/auth/login",
                data=json.dumps({"email": email, "password": password}).encode(),
                headers={"Content-Type": "application/json", "Origin": WEB}, method="POST")
with opener.open(login, timeout=10) as response:
    assert response.status == 200


def preview(url):
    with opener.open(WEB + url, timeout=10) as response:
        assert response.status == 200
        return json.load(response)


exact = preview(path)
assert exact["lineage_verified"] and exact["can_compare"] and not exact["publishable"]
assert exact["changes"]["placements"]["added"] == ["c.hot.rolling|kb.s09.05", "c.slab|kb.s05.02"]
assert len(exact["source_license_assessments"]) == 14
assert all(item["status"] == "unresolved" for item in exact["source_license_assessments"])
legacy_path = "/api/v1/ops/kb/packages/" + quote(legacy_id, safe="") + "/preview?baseline_id=" + quote(base_id, safe="")
old = preview(legacy_path)
assert old["can_compare"] and not old["lineage_verified"]
assert "baseline_lineage_unverified" in old["data_gaps"]
mismatch = preview(path + "?baseline_id=" + quote(legacy_id, safe=""))
assert not mismatch["can_compare"] and "baseline_id_conflict" in mismatch["version_conflicts"]

readback = '''
import json
from api.entrypoint import app
with app.state.database.connection() as conn:
 print(json.dumps({name: conn.execute(f'SELECT count(*) AS n FROM {name}').fetchone()['n']
                   for name in ('categories','concepts','concept_placements','relations','sources',
                                'revisions','outbox','review_decisions','kb_staging_packages','kb_staging_records')}))
'''
after = json.loads(docker("compose", "exec", "-T", "api", "python", "-", input=readback))
assert after == seed_result["counts"]
assert all(after[key] == 0 for key in ("categories", "concepts", "concept_placements",
                                       "relations", "sources", "revisions", "outbox", "review_decisions"))
print("C2 same-origin PostgreSQL exact lineage, 2 placements, 5 rejections, 14 unresolved licenses and GET zero writes passed")
