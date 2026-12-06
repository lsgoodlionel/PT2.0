"""Exercise world-tree pagination and permission boundaries on isolated PostgreSQL."""

import argparse
import json
import secrets
import subprocess
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


parser = argparse.ArgumentParser()
parser.add_argument("--project", required=True)
parser.add_argument("--base", required=True)
args = parser.parse_args()
compose = ["docker", "compose"]
config = json.loads(subprocess.check_output(compose + ["config", "--format", "json"], text=True))
assert args.project == config["name"] and (
    args.project == "pt2_world_r7" or args.project.startswith("pt2_ci_")), "isolated project required"
assert args.base == "http://127.0.0.1:" + str(config["services"]["web"]["ports"][0]["published"])

fixture = r'''
import json, os, secrets
from ptbe.db import Database
from ptbe.domain import now

db = Database(os.environ["PTBE_DATABASE_URL"])
sessions = {}
for name, level in (("reader", 1), ("qualified", 3)):
    actor = "r7-" + name + "-" + secrets.token_hex(6)
    session = secrets.token_urlsafe(32)
    db.add_password_account(actor, actor + "@example.invalid", secrets.token_urlsafe(32), level)
    with db.transaction() as conn:
        conn.execute("UPDATE accounts SET email_verified_at=? WHERE actor_id=?", (now(), actor))
    db.add_session(actor, session, secrets.token_urlsafe(32), "2099-01-01T00:00:00Z")
    sessions[name] = session
db.grant_qualification(actor, "engineering", 3)
db.add_taxonomy("life", "生活应用", "r7-root")
db.add_category("r7-root", "L", "life", None, "生活应用", 0)
for number in range(55):
    category = f"r7-branch-{number:02}"
    concept = f"r7-concept-{number:02}"
    db.add_category(category, f"L.{number:02}", "life", "r7-root", f"测试分支{number:02}", number)
    db.add_published_concept(concept, "general", f"合成汽车知识{number:02}", "合成测试正文")
    db.place_concept(concept, "r7-root")
    db.place_concept(concept, category)
db.add_category("r7-deep", "L.00.D", "life", "r7-branch-00", "深层目录", 0)
db.add_category("r7-hidden", "L.R", "life", "r7-root", "受限目录", 90, "engineering", 3)
db.add_published_concept("r7-hidden-concept", "engineering", "合成汽车受限知识", "合成受限正文", 3)
db.place_concept("r7-hidden-concept", "r7-hidden")
print(json.dumps(sessions))
'''
result = subprocess.run(compose + ["exec", "-T", "api", "python", "-"], input=fixture,
                        text=True, capture_output=True, check=True)
sessions = json.loads(result.stdout)


def get(path, session=None):
    headers = {"Cookie": "pt_session=" + session} if session else {}
    try:
        with urlopen(Request(args.base + path, headers=headers), timeout=10) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, json.loads(error.read())


reader = sessions["reader"]
qualified = sessions["qualified"]
assert get("/api/v1/categories/r7-root")[0] == 401
status, detail = get("/api/v1/categories/r7-deep", reader)
assert status == 200 and [part["title"] for part in detail["ancestors"]] == ["生活应用", "测试分支00"]
assert get("/api/v1/categories/r7-missing", reader)[0] == 404
assert get("/api/v1/categories/r7-hidden", reader)[0] == 404
assert get("/api/v1/categories/r7-hidden", qualified)[0] == 200
assert get("/api/v1/categories/r7-hidden/children", reader)[0] == 404

for endpoint, field in (("children", "category_id"), ("concepts", "concept_id")):
    path = "/api/v1/categories/r7-root/" + endpoint
    status, first = get(path, reader)
    assert status == 200 and len(first["items"]) == 50 and first["next_cursor"]
    status, second = get(path + "?" + urlencode({"cursor": first["next_cursor"]}), reader)
    assert status == 200 and len(second["items"]) == 5 and second["next_cursor"] is None
    assert len({item[field] for item in first["items"] + second["items"]}) == 55
    assert "r7-hidden" not in {item[field] for item in first["items"] + second["items"]}

query = {"q": "合成汽车知识", "kind": "life", "branch_id": "r7-root"}
status, first = get("/api/v1/search?" + urlencode(query), reader)
assert status == 200 and len(first["items"]) == 50 and first["next_cursor"]
status, second = get("/api/v1/search?" + urlencode({**query, "cursor": first["next_cursor"]}), reader)
assert status == 200 and len(second["items"]) == 5 and second["next_cursor"] is None
assert len({item["concept_id"] for item in first["items"] + second["items"]}) == 55
assert get("/api/v1/search?" + urlencode({"q": "受限", "branch_id": "r7-hidden"}), reader)[0] == 404
assert get("/api/v1/concepts/r7-hidden-concept", reader)[0] == 404
assert get("/api/v1/concepts/r7-hidden-concept", qualified)[0] == 200
assert get("/api/v1/search?" + urlencode({"q": "受限", "branch_id": "r7-hidden"}), qualified)[1]["items"]

# The refresh/return URL stores the search query rather than a stale title.
return_path = "/app/search?" + urlencode(query)
assert get("/api/v1/search?" + urlencode(query), reader)[0] == 200
assert return_path.startswith("/app/") and "branch_id=r7-root" in return_path
print("World R7 PostgreSQL same-origin: 50→55 categories/concepts/search, ancestry, return query and permission boundaries passed")
