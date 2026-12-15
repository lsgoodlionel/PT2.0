"""Seed a disposable R29 review database; stdout contains test cookies only."""

import hashlib
import json
import os
import secrets
from datetime import datetime, timedelta, timezone

from psycopg import sql

from ptbe.r29_pg_candidate import CandidatePgDatabase
from ptbe.r29_test_session import install_test_session_schema
from ptbe.review_org_r29 import ReviewOrgService, install_candidate_schema
from ptbe.review_pipeline_r29b2 import install_pipeline_schema


class SyntheticAuthority:
    def may_manage(self, actor, action, domain):
        return actor == "manager" and action in ("assign", "qualification", "professional", "admin")


def main():
    owner = CandidatePgDatabase(
        "host=review_db dbname=r29_candidate user=postgres password=" + os.environ["R29_PG_PASSWORD"],
        verify=False,
    )
    with owner.transaction() as conn:
        conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        conn.execute("CREATE TABLE actors (id TEXT PRIMARY KEY, active INTEGER NOT NULL, auth_epoch INTEGER NOT NULL)")
        conn.execute("CREATE TABLE audit (id BIGSERIAL PRIMARY KEY, actor_id TEXT NOT NULL,"
                     "action TEXT NOT NULL,target_id TEXT NOT NULL,result TEXT NOT NULL,at TEXT NOT NULL)")
        conn.execute("CREATE TABLE public_guard (id INTEGER PRIMARY KEY, marker TEXT NOT NULL)")
        conn.execute("INSERT INTO public_guard VALUES (1,'unchanged')")
    install_candidate_schema(owner)
    install_pipeline_schema(owner)
    install_test_session_schema(owner)
    actors = ("manager", "author", "submitter", "uploader", "stakeholder",
              "expert-a", "expert-b", "expert-c", "admin", "outsider")
    expiry = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat()
    credentials = {}
    with owner.transaction() as conn:
        for actor in actors:
            session, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            credentials[actor] = {"pt_session": session, "pt_csrf": csrf}
            conn.execute("INSERT INTO actors VALUES (?,1,1)", (actor,))
            conn.execute("INSERT INTO r29_test_sessions VALUES (?,?,?,?,0,1)",
                         (hashlib.sha256(session.encode()).hexdigest(), actor,
                          hashlib.sha256(csrf.encode()).hexdigest(), expiry))
        conn.raw.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
            sql.Identifier("r29_runtime"), sql.Literal(os.environ["R29_RUNTIME_PASSWORD"])))
        conn.execute("GRANT USAGE ON SCHEMA public TO r29_runtime")
        tables = ("actors", "audit", "r29_org_grants", "r29_org_events", "r29_review_cases",
                  "r29_review_decisions", "r29_org_idempotency", "r29b2_cases",
                  "r29b2_source_permissions", "r29b2_model_runs", "r29b2_assignments",
                  "r29b2_opinions", "r29b2_finals", "r29b2_idempotency", "r29_test_sessions")
        for table in tables:
            conn.execute("GRANT SELECT ON " + table + " TO r29_runtime")
        for table in tables[1:]:
            if table != "r29_test_sessions":
                conn.execute("GRANT INSERT ON " + table + " TO r29_runtime")
        conn.execute("GRANT UPDATE ON r29_org_grants,r29b2_cases TO r29_runtime")
        conn.execute("GRANT USAGE ON SEQUENCE audit_id_seq TO r29_runtime")
    runtime = CandidatePgDatabase(
        "host=review_db dbname=r29_candidate user=r29_runtime password=" +
        os.environ["R29_RUNTIME_PASSWORD"])
    org = ReviewOrgService(runtime, enabled=True, authority=SyntheticAuthority())
    for expert in ("expert-a", "expert-b", "expert-c"):
        for kind, level in (("qualification", 3), ("professional", 0)):
            org.change_grant("manager", expert, kind, "engineering", level=level,
                             expires_at=expiry, idempotency_key=expert + kind)
    org.change_grant("manager", "admin", "admin", "*", level=0,
                     expires_at=expiry, idempotency_key="admin-role")
    print(json.dumps(credentials, sort_keys=True))


if __name__ == "__main__":
    main()
