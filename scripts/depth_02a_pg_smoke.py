"""Exercise 22 one-hop edges through the isolated same-origin PostgreSQL stack."""

import json
import subprocess
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


PROJECT = "pt2_ci_depth02a_eng"
BASE = "http://127.0.0.1:23181"
COMPOSE = ["docker", "compose", "--env-file", ".env", "-f", "compose.yaml",
           "-f", ".env.depth02a-network.yaml", "-p", PROJECT]
config = json.loads(subprocess.check_output(COMPOSE + ["config", "--format", "json"], text=True))
assert config["name"] == PROJECT
assert str(config["services"]["web"]["ports"][0]["published"]) == "23181"

SEED = r'''
import json, os, secrets
from ptbe.db import Database
from ptbe.domain import now
db=Database(os.environ["PTBE_DATABASE_URL"])
people={}
for name,level in (("l1",1),("l3",3)):
    actor="depth-"+name+"-"+secrets.token_hex(6)
    session=secrets.token_urlsafe(32)
    db.add_password_account(actor,actor+"@example.invalid",secrets.token_urlsafe(32),level)
    with db.transaction() as conn:
        conn.execute("UPDATE accounts SET email_verified_at=? WHERE actor_id=?",(now(),actor))
    db.add_session(actor,session,secrets.token_urlsafe(32),"2099-01-01T00:00:00Z")
    people[name]={"actor":actor,"session":session}
db.grant_qualification(people["l3"]["actor"],"restricted",3)
db.add_published_concept("syn.root","general","合成根","合成正文")
db.add_source("syn.source","合成公开依据")
db.add_source("syn.private.source","受限合成依据")
for i in range(22):
    private=i==21
    db.add_published_concept(f"syn.target.{i:02d}","restricted" if private else "general",f"合成目标 {i:02d}","合成正文",3 if private else 1)
    db.add_relation(f"syn.rel.{i:02d}","syn.root",f"syn.target.{i:02d}","USES_INPUT","合成适用范围","syn.private.source" if private else "syn.source")
print(json.dumps(people))
'''
result = subprocess.run(COMPOSE + ["exec", "-T", "api", "python", "-"], input=SEED,
                        text=True, capture_output=True, check=True)
people = json.loads(result.stdout)
checks = []


def check(value, name):
    assert value, name
    checks.append(name)


def get(who, concept="syn.root", direction="out", limit=20, cursor=None):
    query = {"direction": direction, "limit": limit}
    if cursor:
        query["cursor"] = cursor
    path = f"/api/v1/concepts/{concept}/relations?" + urlencode(query)
    request = Request(BASE + path, headers={"Cookie": "pt_session=" + people[who]["session"]})
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


first_status, first = get("l3")
check(first_status == 200 and len(first["items"]) == 20 and bool(first["next_cursor"]), "l3_first_20")
second_status, second = get("l3", cursor=first["next_cursor"])
check(second_status == 200 and len(second["items"]) == 2 and second["next_cursor"] is None, "l3_last_2")
rows = first["items"] + second["items"]
check([row["relation_id"] for row in rows] == [f"syn.rel.{i:02d}" for i in range(22)], "stable_ids")
check(all(row["direction"] == "out" and row["label"] == "可使用原料" and row["target"]["concept_id"] == row["to_concept_id"] for row in rows), "out_projection")
status, inverse = get("l3", "syn.target.00", "in")
check(status == 200 and len(inverse["items"]) == 1 and inverse["items"][0]["relation_id"] == "syn.rel.00" and inverse["items"][0]["label"] == "可作为原料", "inverse_same_edge")
check(get("l3", direction="in")[1] == {"items": [], "next_cursor": None}, "root_in_empty")
check(len(get("l3", direction="both", limit=100)[1]["items"]) == 22, "both_22")
l1_first = get("l1")[1]
l1_second = get("l1", cursor=l1_first["next_cursor"])[1]
check(len(l1_first["items"]) == 20 and len(l1_second["items"]) == 1 and l1_second["next_cursor"] is None, "l1_20_plus_1")
check("syn.rel.21" not in json.dumps(l1_first) + json.dumps(l1_second) and "受限合成依据" not in json.dumps(l1_first) + json.dumps(l1_second), "l1_private_hidden")

REVOKE = r'''
import os,sys
from ptbe.db import Database
db=Database(os.environ["PTBE_DATABASE_URL"])
with db.transaction() as conn:
    conn.execute("DELETE FROM qualifications WHERE actor_id=? AND domain_code='restricted'",(sys.argv[1],))
'''
subprocess.run(COMPOSE + ["exec", "-T", "api", "python", "-c", REVOKE, people["l3"]["actor"]], check=True, capture_output=True, text=True)
status, after = get("l3", cursor=first["next_cursor"])
check(status == 200 and [row["relation_id"] for row in after["items"]] == ["syn.rel.20"] and after["next_cursor"] is None, "revoked_old_cursor")
check(get("l3", "syn.target.21", "in")[0] == 404, "revoked_inverse_404")
check("syn.rel.21" not in json.dumps(get("l3", direction="both", limit=100)[1]), "revoked_fresh_hidden")
check(get("l3", cursor="bad-cursor")[0] == 422, "invalid_cursor_422")
print(json.dumps({"engine": "postgresql", "same_origin": True, "checks": len(checks), "edges": 22, "result": "passed"}, sort_keys=True))
