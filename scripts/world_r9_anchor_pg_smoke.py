"""Verify a later-page item disappears when its PostgreSQL qualification is revoked."""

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
    args.project == "pt2_world_r9" or is_ci_project(config)), "isolated project required"
assert args.base == "http://127.0.0.1:" + str(config["services"]["web"]["ports"][0]["published"])

fixture = r'''
import json, os, secrets
from ptbe.db import Database
from ptbe.domain import now

db = Database(os.environ["PTBE_DATABASE_URL"])
actor = "r9-reader-" + secrets.token_hex(6)
session = secrets.token_urlsafe(32)
db.add_password_account(actor, actor + "@example.invalid", secrets.token_urlsafe(32), 3)
with db.transaction() as conn:
    conn.execute("UPDATE accounts SET email_verified_at=? WHERE actor_id=?", (now(), actor))
db.add_session(actor, session, secrets.token_urlsafe(32), "2099-01-01T00:00:00Z")
db.grant_qualification(actor, "engineering", 3)
db.add_taxonomy("life", "生活应用", "r9-life-root")
db.add_category("r9-life-root", "R9.L", "life", None, "生活合成根", 0)
for n in range(55):
    protected = n == 54
    category = f"r9-category-{n:02}"
    concept = f"r9-concept-{n:02}"
    db.add_category(category, f"R9.L.{n:02}", "life", "r9-life-root",
                    f"合成分支{n:02}", n, "engineering" if protected else "general",
                    3 if protected else 1)
    db.add_published_concept(concept, "engineering" if protected else "general",
                             f"合成汽车知识{n:02}", "合成正文", 3 if protected else 1)
    db.place_concept(concept, category)
    db.place_concept(concept, "r9-life-root")
print(json.dumps({"actor": actor, "session": session}))
'''
result = subprocess.run(compose + ["exec", "-T", "api", "python", "-"], input=fixture,
                        text=True, capture_output=True, check=True)
identity = json.loads(result.stdout)


def get(path):
    request = Request(args.base + path, headers={"Cookie": "pt_session=" + identity["session"]})
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, json.loads(error.read())


saved = {}
for suffix, key in (("children", "category_id"), ("concepts", "concept_id"), ("search", "concept_id")):
    path = ("/api/v1/search?" + urlencode({"q": "合成汽车知识", "kind": "life", "branch_id": "r9-life-root"})
            if suffix == "search" else "/api/v1/categories/r9-life-root/" + suffix)
    separator = "&" if "?" in path else "?"
    status, first = get(path)
    assert status == 200 and len(first["items"]) == 50 and first["next_cursor"]
    status, second = get(path + separator + urlencode({"cursor": first["next_cursor"]}))
    assert status == 200 and len(second["items"]) == 5 and second["next_cursor"] is None
    assert len({item[key] for item in first["items"] + second["items"]}) == 55
    saved[suffix] = (path, separator, first["next_cursor"], key)

revoke = r'''
import os,sys
from ptbe.db import Database
db=Database(os.environ["PTBE_DATABASE_URL"])
with db.transaction() as conn:
    conn.execute("DELETE FROM qualifications WHERE actor_id=? AND domain_code='engineering'", (sys.argv[1],))
'''
subprocess.run(compose + ["exec", "-T", "api", "python", "-c", revoke, identity["actor"]],
               check=True, capture_output=True, text=True)
assert get("/api/v1/categories/r9-category-54")[0] == 404
assert get("/api/v1/concepts/r9-concept-54")[0] == 404
assert get("/api/v1/categories/r9-unknown")[0] == 404
assert get("/api/v1/categories/r9-life-root")[0] == 200
for suffix, (path, separator, cursor, key) in saved.items():
    status, second = get(path + separator + urlencode({"cursor": cursor}))
    assert status == 200 and len(second["items"]) == 4 and second["next_cursor"] is None
    assert f"r9-{'category' if suffix == 'children' else 'concept'}-54" not in {item[key] for item in second["items"]}
print("R9 PG later-page revocation: saved cursors yield 4 safe items; restricted item and deep link 404")
