"""Install only disposable R29 G23 tables and test identities; no formal migration."""

import hashlib
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from psycopg import sql

from ptbe.g23_candidate import CASE, DRAFT, NIST, NIST_VERSION, PARAGRAPHS, USES, VERSION, install_g23_schema
from ptbe.r29_pg_candidate import CandidatePgDatabase
from ptbe.r29_test_session import install_test_session_schema
from ptbe.review_org_r29 import ReviewOrgService, install_candidate_schema
from ptbe.review_pipeline_r29b2 import install_pipeline_schema


class Authority:
    def may_manage(self, actor, action, domain):
        return actor == "manager" and action in ("assign", "qualification", "professional", "admin")


def main():
    if os.environ.get("APP_ENV") != "test" or os.environ.get("G23_ENABLE") != "1":
        raise RuntimeError("synthetic seed closed")
    owner = CandidatePgDatabase(os.environ["G23_OWNER_URL"], verify=False)
    with owner.transaction() as c:
        c.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        c.execute("CREATE TABLE actors (id TEXT PRIMARY KEY, active INTEGER NOT NULL, auth_epoch INTEGER NOT NULL)")
        c.execute("CREATE TABLE audit (id BIGSERIAL PRIMARY KEY, actor_id TEXT NOT NULL,"
                  "action TEXT NOT NULL,target_id TEXT NOT NULL,result TEXT NOT NULL,at TEXT NOT NULL)")
        c.execute("CREATE TABLE public_guard (id INTEGER PRIMARY KEY, marker TEXT NOT NULL)")
        c.execute("INSERT INTO public_guard VALUES (1,'unchanged')")
    install_candidate_schema(owner)
    install_pipeline_schema(owner)
    install_test_session_schema(owner)
    install_g23_schema(owner)
    actors = ("manager", "author", "submitter", "uploader", "stakeholder", "expert-a",
              "expert-b", "expert-c", "admin", "reader", "outsider")
    expiry = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat()
    credentials = {}
    with owner.transaction() as c:
        for actor in actors:
            session, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            credentials[actor] = {"pt_session": session, "pt_csrf": csrf}
            c.execute("INSERT INTO actors VALUES (?,1,1)", (actor,))
            c.execute("INSERT INTO r29_test_sessions VALUES (?,?,?,?,0,1)",
                      (hashlib.sha256(session.encode()).hexdigest(), actor,
                       hashlib.sha256(csrf.encode()).hexdigest(), expiry))
        c.execute("INSERT INTO g23_reader_grants VALUES (?,?,0)", ("reader", expiry))
        for source, version in ((DRAFT, VERSION), (NIST, NIST_VERSION)):
            c.execute("INSERT INTO g23_source_versions VALUES (?,?,1,1)", (source, version))
            for model in ("model-a", "model-b", "model-c"):
                for use in (("process", "transfer") if model == "model-a" else ("process",)):
                    c.execute("INSERT INTO g23_processing_rights VALUES (?,?,?,?,?,?,?,?)",
                              (CASE, source, model, use, VERSION, "allow", expiry,
                               "isolated-synthetic-processing-right"))
            for block in (PARAGRAPHS if source == DRAFT else ("*",)):
                for use in USES:
                    c.execute("INSERT INTO g23_rights VALUES (?,?,?,?,?,?,1)",
                              (source, block, version, use, "allow", expiry))
        c.raw.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
            sql.Identifier("g23_runtime"), sql.Literal(os.environ["G23_RUNTIME_PASSWORD"])))
        c.execute("GRANT USAGE ON SCHEMA public TO g23_runtime")
        tables = ("actors", "audit", "r29_org_grants", "r29_org_events", "r29_review_cases",
                  "r29_review_decisions", "r29_org_idempotency", "r29b2_cases",
                  "r29b2_source_permissions", "r29b2_model_runs", "r29b2_assignments",
                  "r29b2_opinions", "r29b2_finals", "r29b2_idempotency", "r29_test_sessions",
                  "g23_rights", "g23_source_versions", "g23_processing_rights", "g23_reader_grants",
                  "g23_exports", "g23_idempotency", "g23_audit")
        for table in tables:
            c.execute("GRANT SELECT ON " + table + " TO g23_runtime")
        for table in tables[1:]:
            if table not in ("r29_test_sessions", "g23_reader_grants", "g23_rights", "g23_source_versions",
                             "g23_processing_rights"):
                c.execute("GRANT INSERT ON " + table + " TO g23_runtime")
        c.execute("GRANT UPDATE ON r29_org_grants,r29b2_cases,g23_rights,g23_source_versions TO g23_runtime")
        c.execute("GRANT USAGE ON SEQUENCE audit_id_seq,g23_audit_id_seq TO g23_runtime")
    runtime = CandidatePgDatabase(os.environ["G23_DATABASE_URL"])
    org = ReviewOrgService(runtime, enabled=True, authority=Authority())
    for expert in ("expert-a", "expert-b", "expert-c"):
        for kind, level in (("qualification", 3), ("professional", 0)):
            org.change_grant("manager", expert, kind, "engineering", level=level,
                             expires_at=expiry, idempotency_key=expert + kind)
    org.change_grant("manager", "admin", "admin", "*", level=0,
                     expires_at=expiry, idempotency_key="admin-role")
    output = Path(os.environ["G23_SESSION_FILE"])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(credentials, sort_keys=True))
    output.chmod(0o600)
    print("synthetic seed complete; credential file stored outside repository")


if __name__ == "__main__":
    main()
