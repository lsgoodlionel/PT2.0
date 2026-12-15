"""Exercise a disposable, server-side session against the integrated public API.

Run only on an isolated Compose project. No fixed account or session value is stored.
"""

import argparse
import json
import subprocess
import urllib.error
import urllib.parse
import urllib.request

from ci_isolation import is_ci_project


PROVISION = r'''
import json, os, secrets
from ptbe.db import Database
from ptbe.domain import now

db = Database(os.environ.get("PTBE_DATABASE_URL") or os.environ["PTBE_DATABASE"])
sessions = {}
for name, level in (("l1", 1), ("l3", 3)):
    actor = "smoke-" + name + "-" + secrets.token_hex(6)
    session = secrets.token_urlsafe(32)
    db.add_password_account(actor, actor + "@example.invalid", secrets.token_urlsafe(32), level)
    with db.transaction() as conn:
        conn.execute("UPDATE accounts SET email_verified_at=? WHERE actor_id=?", (now(), actor))
    db.add_session(actor, session, secrets.token_urlsafe(32), "2099-01-01T00:00:00Z")
    sessions[name] = {"actor": actor, "session": session}
db.grant_qualification(sessions["l3"]["actor"], "engineering", 3)
db.add_taxonomy("life", "生活应用", "life-root")
db.add_taxonomy("discipline", "学科目录", "discipline-root")
db.add_category("life-root", "L", "life", None, "生活应用", 0)
db.add_category("life-auto", "L.AUTO", "life", "life-root", "出行用车", 1)
db.add_category("discipline-root", "D", "discipline", None, "学科目录", 0)
db.add_category("discipline-auto", "D.AUTO", "discipline", "discipline-root", "工程交通", 1)
db.add_category("discipline-restricted", "D.R", "discipline", "discipline-root", "专业矿业", 2, "engineering", 3)
db.add_published_concept("car", "engineering", "汽车", "合成正文", summary="合成摘要")
db.add_published_concept("body", "engineering", "车身", "合成正文")
db.add_published_concept("ore", "engineering", "铁矿石", "合成受限正文", 3)
db.place_concept("car", "life-auto")
db.place_concept("car", "discipline-auto")
db.place_concept("body", "discipline-auto")
db.place_concept("ore", "discipline-restricted")
db.add_source("smoke-source", "合成测试依据")
db.attach_source("car", "smoke-source")
db.add_relation("r-body", "car", "body", "HAS_COMPONENT", "测试范围", "smoke-source")
db.add_relation("r-ore", "car", "ore", "USES_MATERIAL", "测试范围", "smoke-source")
print(json.dumps(sessions))
'''


parser = argparse.ArgumentParser()
parser.add_argument("--base", default="http://127.0.0.1:18081")
parser.add_argument("--env-file")
args = parser.parse_args()
base = args.base.rstrip("/")
compose = ["docker", "compose"] + (["--env-file", args.env_file] if args.env_file else [])
config = json.loads(subprocess.check_output(compose + ["config", "--format", "json"], text=True))
if not (is_ci_project(config) or
        config["name"] in {"pt2_pg_02_smoke", "pt2_qa"}):
    raise SystemExit("Refusing to seed public-read data outside a disposable Compose project")

result = subprocess.run(
    compose + ["exec", "-T", "api", "python", "-"],
    input=PROVISION,
    capture_output=True,
    text=True,
    check=True,
)
sessions = json.loads(result.stdout)


def get(path, session=None):
    headers = {"Cookie": "pt_session=" + session} if session else {}
    request = urllib.request.Request(base + path, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=4) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


assert get("/api/v1/me")[0] == 401
assert get("/api/v1/me", sessions["l1"]["session"])[0] == 200
assert get("/api/v1/me", sessions["l3"]["session"])[0] == 200
l1 = sessions["l1"]["session"]
l3 = sessions["l3"]["session"]
status, taxonomies = get("/api/v1/taxonomies", l1)
assert status == 200 and {item["kind"] for item in taxonomies["items"]} == {"life", "discipline"}
for category in ("life-auto", "discipline-auto"):
    status, response = get(f"/api/v1/categories/{category}/concepts", l1)
    assert status == 200 and "car" in {item["concept_id"] for item in response["items"]}
status, car = get("/api/v1/concepts/car", l1)
assert status == 200 and len(car["placements"]) == 2
status, relations = get("/api/v1/concepts/car/relations", l1)
assert status == 200 and {item["relation_id"] for item in relations["items"]} == {"r-body"}
assert get("/api/v1/concepts/ore", l1)[0] == 404
assert get("/api/v1/concepts/ore", l3)[0] == 200
status, relations = get("/api/v1/concepts/car/relations", l3)
assert status == 200 and {item["relation_id"] for item in relations["items"]} == {"r-body", "r-ore"}
query = urllib.parse.urlencode({"q": "铁矿"})
assert get("/api/v1/search?" + query, l1)[1]["items"] == []
assert get("/api/v1/search?" + query, l3)[1]["items"][0]["concept_id"] == "ore"
filters = urllib.parse.urlencode({"q": "汽车", "kind": "life", "branch_id": "life-root",
                                  "type": "general", "relation_type": "HAS_COMPONENT"})
status, found = get("/api/v1/search?" + filters, l1)
assert status == 200 and [item["concept_id"] for item in found["items"]] == ["car"]
hidden_relation = urllib.parse.urlencode({"q": "汽车", "relation_type": "USES_MATERIAL"})
assert get("/api/v1/search?" + hidden_relation, l1)[1]["items"] == []
assert [item["concept_id"] for item in get("/api/v1/search?" + hidden_relation, l3)[1]["items"]] == ["car"]
assert get("/api/v1/search?" + urllib.parse.urlencode({"q": "汽车", "type": "unknown"}), l1)[0] == 422
assert get("/api/v1/search?" + urllib.parse.urlencode({"q": "汽车", "relation_type": "unknown"}), l1)[0] == 422
print("Isolated PostgreSQL public-read and type/relation filter smoke passed")
