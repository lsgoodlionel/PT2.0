"""Exercise W2 personal trees against this isolated same-origin PostgreSQL stack."""

import argparse
from http.cookiejar import CookieJar
import json
from pathlib import Path
import secrets
import subprocess
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

from ci_isolation import is_ci_project


parser = argparse.ArgumentParser()
parser.add_argument("--base", default="http://127.0.0.1:20181")
args = parser.parse_args()
base = args.base.rstrip("/")
config = json.loads(subprocess.check_output(["docker", "compose", "config", "--format", "json"], text=True))
assert config["name"] in {"pt2_w2_r5", "pt2_r6_eng", "pt2_world_r7", "pt2_world_r8", "pt2_world_r9", "pt2_share_r10"} or is_ci_project(config)
assert base == "http://127.0.0.1:" + str(config["services"]["web"]["ports"][0]["published"])

suffix = secrets.token_hex(8)
owner_id = "syn.w2.owner." + suffix
other_id = "syn.w2.other." + suffix
concept_id = "syn.w2.concept." + suffix
owner_email = owner_id + "@example.invalid"
other_email = other_id + "@example.invalid"
password = secrets.token_urlsafe(24)

seed = (f"OWNER={owner_id!r}\nOTHER={other_id!r}\nCONCEPT={concept_id!r}\n"
        f"OWNER_EMAIL={owner_email!r}\nOTHER_EMAIL={other_email!r}\nPASSWORD={password!r}\n") + '''
from datetime import datetime, timezone
from api.entrypoint import app
db = app.state.database
assert db.postgres
for actor, email, level in ((OWNER, OWNER_EMAIL, 3), (OTHER, OTHER_EMAIL, 1)):
    db.add_password_account(actor, email, PASSWORD, level)
    with db.transaction() as conn:
        conn.execute('UPDATE accounts SET email_verified_at=? WHERE actor_id=?',
                     (datetime.now(timezone.utc).isoformat(), actor))
db.grant_qualification(OWNER, 'engineering', 3)
db.add_published_concept(CONCEPT, 'engineering', '合成汽车概念', '合成正文', 3)
print('synthetic W2 fixture ready; credentials withheld')
'''
subprocess.run(["docker", "compose", "exec", "-T", "api", "python", "-"],
               input=seed, text=True, capture_output=True, check=True)


def counts():
    sql = "SELECT (SELECT count(*) FROM concepts),(SELECT count(*) FROM revisions)," \
          "(SELECT count(*) FROM relations),(SELECT count(*) FROM personal_trees)," \
          "(SELECT count(*) FROM personal_tree_revisions);"
    output = subprocess.check_output(["docker", "compose", "exec", "-T", "db", "psql", "-U", "pt2",
                                      "-d", "pt2", "-Atc", sql], text=True).strip()
    return tuple(map(int, output.split("|")))


before = counts()
assert before[3:] == (0, 0)


def client(email):
    jar = CookieJar()
    opener = build_opener(HTTPCookieProcessor(jar))

    def call(path, method="GET", payload=None, key=None):
        headers = {"Origin": base} if method != "GET" else {}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if key:
            headers["Idempotency-Key"] = key
        if method in ("POST", "PUT") and path != "/api/v1/auth/login":
            csrf = next((item.value for item in jar if item.name == "pt_csrf"), None)
            if csrf:
                headers["X-CSRF-Token"] = csrf
        body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        request = Request(base + path, data=body, headers=headers, method=method)
        try:
            with opener.open(request, timeout=8) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            return error.code, json.load(error)

    status, _ = call("/api/v1/auth/login", "POST", {"email": email, "password": password})
    assert status == 200
    return call


for path in ("/app/my-trees", "/app/my-trees/example"):
    with urlopen(base + path, timeout=5) as response:
        assert response.status == 200
        assert response.read() == Path("web/index.html").read_bytes()

bad_origin = Request(base + "/api/v1/auth/login",
                     data=json.dumps({"email": owner_email, "password": password}).encode(),
                     headers={"Content-Type": "application/json", "Origin": base.replace("http://", "https://", 1)},
                     method="POST")
try:
    urlopen(bad_origin, timeout=5)
except HTTPError as error:
    assert error.code == 403
else:
    raise AssertionError("wrong-protocol Origin accepted")

owner = client(owner_email)
other = client(other_email)
status, created = owner("/api/v1/personal-trees", "POST", {"title": "我的合成知识树"}, "create-" + suffix)
assert status == 201 and created["version"] == 1
tree_id = created["tree_id"]
root = {key: value for key, value in created["nodes"][0].items() if key != "concept"}
child = {"id": "child-" + suffix, "parent_id": root["id"], "title": "汽车", "note": "私有备注",
         "sort_key": 0, "concept_id": concept_id, "canvas_x": 12.5, "canvas_y": 7.0}
save = {"expected_version": 1, "title": "我的合成知识树", "nodes": [root, child]}
path = "/api/v1/personal-trees/" + tree_id
status, saved = owner(path, "PUT", save, "save-" + suffix)
assert status == 200 and saved["version"] == 2
assert saved["nodes"][1]["concept"]["title"] == "合成汽车概念"
status, reopened = owner(path)
assert status == 200 and reopened["version"] == 2 and reopened["nodes"][1]["concept_id"] == concept_id
assert owner(path, "PUT", save, "save-" + suffix)[1]["version"] == 2
assert owner(path, "PUT", save, "different-" + suffix)[0] == 409
assert other(path)[0] == 404
assert other(path, "PUT", save, "foreign-" + suffix)[0] == 404

revoke = f'''
from api.entrypoint import app
with app.state.database.transaction() as conn:
 conn.execute('DELETE FROM qualifications WHERE actor_id=? AND domain_code=?', ({owner_id!r}, 'engineering'))
print('synthetic qualification revoked')
'''
subprocess.run(["docker", "compose", "exec", "-T", "api", "python", "-"],
               input=revoke, text=True, capture_output=True, check=True)
status, hidden = owner(path)
assert status == 200 and hidden["nodes"][1]["concept_id"] is None
assert hidden["nodes"][1]["concept"] is None and hidden["nodes"][1]["reference_unavailable"]
nodes = [{key: value for key, value in node.items() if key != "concept"} for node in hidden["nodes"]]
nodes[0]["note"] = "撤权期间编辑私有备注"
status, updated = owner(path, "PUT", {"expected_version": 2, "title": hidden["title"], "nodes": nodes},
                        "hidden-" + suffix)
assert status == 200 and updated["version"] == 3 and updated["nodes"][1]["reference_unavailable"]
restore = f'''
from api.entrypoint import app
app.state.database.grant_qualification({owner_id!r}, 'engineering', 3)
print('synthetic qualification restored')
'''
subprocess.run(["docker", "compose", "exec", "-T", "api", "python", "-"],
               input=restore, text=True, capture_output=True, check=True)
status, restored = owner(path)
assert status == 200 and restored["version"] == 3
assert restored["nodes"][1]["concept_id"] == concept_id
assert restored["nodes"][0]["note"] == "撤权期间编辑私有备注"
after = counts()
assert after[:3] == before[:3] and after[3:] == (1, 3)
assert owner("/api/v1/auth/logout", "POST")[0] == 200
assert owner(path)[0] == 401
print("W2 same-origin PG create/save/reopen, idempotency, conflict, cross-owner denial, hidden reference roundtrip and zero public writes passed")
