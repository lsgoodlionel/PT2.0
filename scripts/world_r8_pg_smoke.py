"""Prepare and verify dynamic world roots, pagination and revocation on isolated PG."""

import argparse
import json
import subprocess
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ci_isolation import is_ci_project


parser = argparse.ArgumentParser()
parser.add_argument("--project", required=True)
parser.add_argument("--base", required=True)
args = parser.parse_args()
compose = ["docker", "compose"]
config = json.loads(subprocess.check_output(compose + ["config", "--format", "json"], text=True))
assert args.project == config["name"] and (
    args.project in {"pt2_world_r8", "pt2_world_r9"} or is_ci_project(config)), "isolated project required"
assert args.base == "http://127.0.0.1:" + str(config["services"]["web"]["ports"][0]["published"])

fixture = r'''
import json, os, secrets
from ptbe.db import Database
from ptbe.domain import now

db = Database(os.environ["PTBE_DATABASE_URL"])
identities = {}
for name, level in (("reader", 1), ("qualified", 3)):
    actor = "r8-" + name + "-" + secrets.token_hex(6)
    session = secrets.token_urlsafe(32)
    db.add_password_account(actor, actor + "@example.invalid", secrets.token_urlsafe(32), level)
    with db.transaction() as conn:
        conn.execute("UPDATE accounts SET email_verified_at=? WHERE actor_id=?", (now(), actor))
    db.add_session(actor, session, secrets.token_urlsafe(32), "2099-01-01T00:00:00Z")
    identities[name] = {"actor": actor, "session": session}
db.grant_qualification(identities["qualified"]["actor"], "engineering", 3)
db.add_taxonomy("life", "生活应用", "r8-life-root")
db.add_taxonomy("discipline", "学科目录", "r8-discipline-root")
db.add_category("r8-life-root", "R8.L", "life", None, "生活合成根", 0)
db.add_category("r8-discipline-root", "R8.D", "discipline", None, "学科合成根", 0,
                "engineering", 3)
for kind, root in (("life", "r8-life-root"), ("discipline", "r8-discipline-root")):
    for number in range(55):
        category = f"r8-{kind}-branch-{number:02}"
        concept = f"r8-{kind}-concept-{number:02}"
        db.add_category(category, f"R8.{kind}.{number:02}", kind, root, f"合成分支{number:02}", number)
        protected = kind == "discipline" and number == 0
        db.add_published_concept(concept, "engineering" if protected else "general",
                                 f"合成汽车知识{kind}{number:02}", "合成正文",
                                 3 if protected else 1)
        db.place_concept(concept, category)
        db.place_concept(concept, root)
print(json.dumps(identities))
'''
result = subprocess.run(compose + ["exec", "-T", "api", "python", "-"], input=fixture,
                        text=True, capture_output=True, check=True)
identities = json.loads(result.stdout)


def get(path, session=None):
    headers = {"Cookie": "pt_session=" + session} if session else {}
    try:
        with urlopen(Request(args.base + path, headers=headers), timeout=10) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, json.loads(error.read())


reader = identities["reader"]["session"]
qualified = identities["qualified"]["session"]
assert get("/api/v1/taxonomies")[0] == 401
status, taxonomies = get("/api/v1/taxonomies", qualified)
assert status == 200 and {x["kind"]: x["root_category_id"] for x in taxonomies["items"]} == {
    "life": "r8-life-root", "discipline": "r8-discipline-root"}
assert [x["kind"] for x in get("/api/v1/taxonomies", reader)[1]["items"]] == ["life"]

for kind, root in (("life", "r8-life-root"), ("discipline", "r8-discipline-root")):
    session = reader if kind == "life" else qualified
    status, detail = get("/api/v1/categories/" + root, session)
    assert status == 200 and detail["ancestors"] == [] and detail["category_id"] == root
    for suffix, key in (("children", "category_id"), ("concepts", "concept_id")):
        path = "/api/v1/categories/" + root + "/" + suffix
        status, first = get(path, session)
        assert status == 200 and len(first["items"]) == 50 and first["next_cursor"]
        status, second = get(path + "?" + urlencode({"cursor": first["next_cursor"]}), session)
        assert status == 200 and len(second["items"]) == 5 and second["next_cursor"] is None
        assert len({item[key] for item in first["items"] + second["items"]}) == 55
    query = {"q": "合成汽车知识", "kind": kind, "branch_id": root}
    status, first = get("/api/v1/search?" + urlencode(query), session)
    assert status == 200 and len(first["items"]) == 50 and first["next_cursor"]
    status, second = get("/api/v1/search?" + urlencode({**query, "cursor": first["next_cursor"]}), session)
    assert status == 200 and len(second["items"]) == 5 and second["next_cursor"] is None
    assert len({item["concept_id"] for item in first["items"] + second["items"]}) == 55

assert get("/api/v1/categories/r8-discipline-root", reader)[0] == 404
assert get("/api/v1/concepts/r8-discipline-concept-00", reader)[0] == 404
assert get("/api/v1/concepts/r8-discipline-concept-00", qualified)[0] == 200
revoke = r'''
import os,sys
from ptbe.db import Database
db=Database(os.environ["PTBE_DATABASE_URL"])
with db.transaction() as conn:
    conn.execute("DELETE FROM qualifications WHERE actor_id=? AND domain_code='engineering'", (sys.argv[1],))
'''
subprocess.run(compose + ["exec", "-T", "api", "python", "-c", revoke,
                          identities["qualified"]["actor"]], check=True, capture_output=True, text=True)
assert get("/api/v1/categories/r8-discipline-root", qualified)[0] == 404
assert get("/api/v1/concepts/r8-discipline-concept-00", qualified)[0] == 404
assert get("/api/v1/search?" + urlencode({"q": "合成汽车知识discipline00", "kind": "discipline"}), qualified)[1]["items"] == []
assert [x["kind"] for x in get("/api/v1/taxonomies", qualified)[1]["items"]] == ["life"]
print("R8 PG fixture: two nondefault roots, each 50→55 categories/concepts/search, revocation passed")
