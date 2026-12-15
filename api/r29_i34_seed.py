"""One-time synthetic I3/I4 PG seed after the frozen G23 seed; no formal migration."""

import json
import os
from datetime import datetime, timedelta, timezone

from ptbe.g23_candidate import DRAFT, NIST, VERSION
from ptbe.i34_candidate import (BLOCKS, CASE, FOUR_BODY, H3_DRAFT, H3_SOURCE, NAV_DELTA,
                                NAV_PROJECTION, NIST_VERSION, ROUTE_CONTRACT, USE_CODES,
                                V2, install_i34_schema)
from ptbe.g23_candidate import _read_exact
from ptbe.r29_pg_candidate import CandidatePgDatabase

from .r29_g23_seed import main as seed_g23


def main():
    if os.environ.get("APP_ENV") != "test" or os.environ.get("I34_ENABLE") != "1":
        raise RuntimeError("I34 synthetic seed closed")
    seed_g23()
    owner = CandidatePgDatabase(os.environ["G23_OWNER_URL"], verify=False)
    install_i34_schema(owner)
    projection = json.loads(_read_exact(os.environ["I34_NAV_PROJECTION_PATH"], NAV_PROJECTION))
    delta = json.loads(_read_exact(os.environ["I34_NAV_DELTA_PATH"], NAV_DELTA))
    bridge = json.loads(_read_exact(os.environ["I34_ROUTE_CONTRACT_PATH"], ROUTE_CONTRACT))
    if not (len(projection["routes"]) == len(delta["operations"]) == len(bridge["routes"])):
        raise RuntimeError("route count mismatch")
    if len(projection["routes"]) != 8:
        raise RuntimeError("route count mismatch")
    operations = {x["route_id"]: x for x in delta["operations"]}
    bridge_routes = {x["route_id"]: x for x in bridge["routes"]}
    expiry = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat()
    with owner.transaction() as c:
        c.execute("INSERT INTO i34_versions VALUES (?,?,?,?,?,?,?)",
                  ("v1", VERSION, None, json.dumps(list(BLOCKS)[:2]),
                   "g23-maintenance-review", VERSION, datetime.now(timezone.utc).isoformat()))
        c.execute("INSERT INTO i34_versions VALUES (?,?,?,?,?,?,?)",
                  ("v2", V2, "v1", json.dumps(list(BLOCKS)), CASE,
                   FOUR_BODY, datetime.now(timezone.utc).isoformat()))
        c.execute("INSERT INTO i34_head VALUES (1,'v2')")
        for version_id, action, source in (("v1", "original_assembly", VERSION),
                                            ("v2", "four_block_assembly", FOUR_BODY)):
            c.execute("INSERT INTO i34_version_events(version_id,action,source_digest,at) VALUES (?,?,?,?)",
                      (version_id, action, source, datetime.now(timezone.utc).isoformat()))
        for route_id, route in projection["routes"].items():
            op, br = operations[route_id], bridge_routes[route_id]
            if (op["entry_id"] != route["entry_id"] or br["entry_id"] != route["entry_id"] or
                    br["source_license"] != "unconfirmed" or br["http_access_allowed"] is not False):
                raise RuntimeError("candidate route mismatch")
            forward = [br["root_category_id"], br["life_category_id"], br["from_concept_id"],
                       br["out_projection"]["relation_id"], br["to_concept_id"], br["subject_category_id"]]
            if len(set(forward)) != 6:
                raise RuntimeError("route duplicate identity")
            meta = {"root_title": op["root_title"], "life_title": op["life_title"],
                    "subject_title": op["subject_title"], "relation_id": br["out_projection"]["relation_id"],
                    "type_code": br["out_projection"]["type_code"],
                    "source_code": br["source_code"], "source_locator": op["source_locator"],
                    "inverse_label": op["inverse_label_candidate"],
                    "titles": {forward[0]: op["root_title"], forward[1]: op["life_title"],
                               forward[2]: op["from_concept_title"], forward[3]: None,
                               forward[4]: op["to_concept_title"], forward[5]: op["subject_title"]}}
            c.execute("INSERT INTO i34_navigation VALUES (?,?,?,?,?)",
                      (route_id, route["entry_id"], json.dumps(forward), json.dumps(list(reversed(forward))),
                       json.dumps(meta, ensure_ascii=False)))
        c.execute("INSERT INTO g23_source_versions VALUES (?,?,1,1)", (H3_SOURCE, H3_DRAFT))
        for block in list(BLOCKS)[2:]:
            for use in USE_CODES:
                c.execute("INSERT INTO g23_rights VALUES (?,?,?,?,?,?,1)",
                          (H3_SOURCE, block, H3_DRAFT, use, "allow", expiry))
        for source in (DRAFT, H3_SOURCE, NIST):
            for model in ("model-a", "model-b", "model-c"):
                for use in (("process", "transfer") if model == "model-a" else ("process",)):
                    c.execute("INSERT INTO g23_processing_rights VALUES (?,?,?,?,?,?,?,?)",
                              (CASE, source, model, use, V2, "allow", expiry,
                               "isolated-synthetic-i34-processing-right"))
        for table in ("i34_versions", "i34_head", "i34_version_events", "i34_navigation",
                      "i34_exports", "i34_idempotency", "i34_audit"):
            c.execute("GRANT SELECT ON " + table + " TO g23_runtime")
        c.execute("GRANT INSERT ON i34_exports,i34_idempotency,i34_audit TO g23_runtime")
        c.execute("GRANT USAGE ON SEQUENCE i34_audit_id_seq TO g23_runtime")
    print("I34 synthetic seed complete; external drafts remain read-only")


if __name__ == "__main__":
    main()
