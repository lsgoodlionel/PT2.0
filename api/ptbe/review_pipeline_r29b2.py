"""Isolated R29-B2 synthetic review pipeline; no model network or publication."""

import hashlib
import json
from dataclasses import dataclass
from uuid import uuid4

from .review_org_r29 import OrgRejected, ReviewOrgService, _active, _digest, _stamp


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    mode: str  # online or local; the injected adapter decides how to run
    adapter: object


class DenyPermissions:
    """Default source/model rights adapter denies every processing purpose."""

    def decision(self, case_id, digest, source_id, model_id, use_code):
        return None


class DenyCaseRegistry:
    """Default trusted case metadata adapter has no cases."""

    def snapshot(self, case_id, digest):
        return None


def install_pipeline_schema(database):
    """Unnumbered disposable schema, installed explicitly after R29-9."""
    with database.transaction() as conn:
        conn.execute("CREATE TABLE r29b2_cases (id TEXT PRIMARY KEY, author_id TEXT NOT NULL,"
                     "domains_json TEXT NOT NULL, digest_sha256 TEXT NOT NULL, state TEXT NOT NULL,"
                     "round INTEGER NOT NULL, revision INTEGER NOT NULL, expert_count INTEGER NOT NULL,"
                     "submitter_id TEXT NOT NULL, uploader_id TEXT NOT NULL,"
                     "stakeholders_json TEXT NOT NULL, source_ids_json TEXT NOT NULL,"
                     "source_classes_json TEXT NOT NULL)")
        conn.execute("CREATE TABLE r29b2_source_permissions (case_id TEXT NOT NULL "
                     "REFERENCES r29b2_cases(id), round INTEGER NOT NULL, source_id TEXT NOT NULL,"
                     "model_id TEXT NOT NULL, use_code TEXT NOT NULL, authority_ref TEXT NOT NULL,"
                     "expires_at TEXT NOT NULL, PRIMARY KEY(case_id,round,source_id,model_id,use_code))")
        conn.execute("CREATE TABLE r29b2_model_runs (case_id TEXT NOT NULL REFERENCES r29b2_cases(id),"
                     "round INTEGER NOT NULL, model_id TEXT NOT NULL, mode TEXT NOT NULL,"
                     "digest_sha256 TEXT NOT NULL, output_digest TEXT NOT NULL, at TEXT NOT NULL,"
                     "PRIMARY KEY(case_id,round,model_id))")
        conn.execute("CREATE TABLE r29b2_assignments (case_id TEXT NOT NULL REFERENCES r29b2_cases(id),"
                     "round INTEGER NOT NULL, expert_id TEXT NOT NULL, domain_code TEXT NOT NULL,"
                     "assigned_by TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY(case_id,round,expert_id))")
        conn.execute("CREATE TABLE r29b2_opinions (case_id TEXT NOT NULL REFERENCES r29b2_cases(id),"
                     "round INTEGER NOT NULL, expert_id TEXT NOT NULL, digest_sha256 TEXT NOT NULL,"
                     "verdict TEXT NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL,"
                     "PRIMARY KEY(case_id,round,expert_id))")
        conn.execute("CREATE TABLE r29b2_finals (case_id TEXT NOT NULL REFERENCES r29b2_cases(id),"
                     "round INTEGER NOT NULL, admin_id TEXT NOT NULL, digest_sha256 TEXT NOT NULL,"
                     "verdict TEXT NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL,"
                     "PRIMARY KEY(case_id,round))")
        conn.execute("CREATE TABLE r29b2_idempotency (actor_id TEXT NOT NULL, action TEXT NOT NULL,"
                     "request_key TEXT NOT NULL, request_digest TEXT NOT NULL, response_json TEXT NOT NULL,"
                     "PRIMARY KEY(actor_id,action,request_key))")


class ReviewPipeline:
    def __init__(self, database, *, enabled=False, authority=None, permissions=None,
                 case_registry=None, models=(), expert_count=3):
        self.database = database
        self.enabled = enabled
        self.org = ReviewOrgService(database, enabled=enabled, authority=authority)
        self.permissions = permissions or DenyPermissions()
        self.case_registry = case_registry or DenyCaseRegistry()
        self.models = tuple(models)
        self.expert_count = expert_count
        if not 3 <= expert_count <= 5:
            raise ValueError("expert count must be 3-5")
        if (len(self.models) != 3 or len({x.model_id for x in self.models}) != 3 or
                len({id(x.adapter) for x in self.models}) != 3 or any(
                x.mode not in ("online", "local") or not x.model_id or x.adapter is None
                for x in self.models)):
            raise ValueError("exactly three distinct configured model adapters required")

    def _ready(self):
        if not self.enabled:
            raise OrgRejected("feature_disabled")

    def _case(self, conn, case_id):
        row = conn.execute("SELECT * FROM r29b2_cases WHERE id=?", (case_id,)).fetchone()
        if not row:
            raise OrgRejected("hidden")
        return row

    def _cas(self, row, digest, revision):
        if row["digest_sha256"] != digest or row["revision"] != revision:
            raise OrgRejected("case_revision_conflict")

    def _idem(self, conn, actor, action, key, payload):
        if not key or len(key) > 200:
            raise OrgRejected("idempotency_key_invalid")
        digest = _digest(payload)
        row = conn.execute("SELECT request_digest,response_json FROM r29b2_idempotency "
                           "WHERE actor_id=? AND action=? AND request_key=?",
                           (actor, action, key)).fetchone()
        if row:
            if row["request_digest"] != digest:
                raise OrgRejected("idempotency_conflict")
            return json.loads(row["response_json"]), digest
        return None, digest

    def _save(self, conn, actor, action, key, digest, result):
        conn.execute("INSERT INTO r29b2_idempotency VALUES (?,?,?,?,?)",
                     (actor, action, key, digest, json.dumps(result, sort_keys=True)))

    def _audit(self, conn, actor, action, case_id, result):
        conn.execute("INSERT INTO audit(actor_id,action,target_id,result,at) VALUES (?,?,?,?,?)",
                     (actor, action, case_id, result, _stamp()))

    def _manager(self, conn, actor, domains):
        self.org._actor(conn, actor)
        if not all(self.org.authority.may_manage(actor, "assign", domain) for domain in domains):
            raise OrgRejected("issuer_ineligible")

    def _source_permissions(self, case):
        """Check every source/model processing right before any adapter invocation."""
        checks = []
        source_classes = json.loads(case["source_classes_json"])
        for source_id in json.loads(case["source_ids_json"]):
            for model in self.models:
                if model.mode == "online" and source_classes[source_id] in ("restricted", "personal"):
                    raise OrgRejected("model_transfer_forbidden")
                for use_code in (("process", "transfer") if model.mode == "online" else ("process",)):
                    decision = self.permissions.decision(case["id"], case["digest_sha256"],
                                                         source_id, model.model_id, use_code)
                    if not isinstance(decision, dict) or decision.get("allowed") is not True or (
                            decision.get("case_digest") != case["digest_sha256"] or
                            decision.get("source_id") != source_id or
                            decision.get("model_id") != model.model_id or
                            decision.get("use_code") != use_code or
                            not decision.get("authority_ref") or not _active(decision.get("expires_at"))):
                        raise OrgRejected("model_transfer_forbidden" if use_code == "transfer"
                                          else "source_processing_forbidden")
                    checks.append((source_id, model.model_id, use_code,
                                   decision["authority_ref"], decision["expires_at"]))
        return checks

    def _registry_current(self, case):
        snapshot = self.case_registry.snapshot(case["id"], case["digest_sha256"])
        expected = {"author_id": case["author_id"],
                    "submitter_id": case["submitter_id"],
                    "uploader_id": case["uploader_id"],
                    "domains": json.loads(case["domains_json"]),
                    "stakeholders": json.loads(case["stakeholders_json"]),
                    "source_ids": json.loads(case["source_ids_json"]),
                    "source_classes": json.loads(case["source_classes_json"])}
        if snapshot != expected:
            raise OrgRejected("case_evidence_changed")

    def _expert(self, conn, actor, domain):
        role = self.org._grant(conn, actor, "professional", domain)
        qual = self.org._grant(conn, actor, "qualification", domain)
        return bool(role and qual and qual["level"] >= 3 and
                    not role["revoked_at"] and not qual["revoked_at"] and
                    _active(role["expires_at"]) and _active(qual["expires_at"]) and
                    conn.execute("SELECT 1 FROM actors WHERE id=? AND active=1", (actor,)).fetchone())

    def create(self, author, case_id, domains, digest_sha256, *, submitter_id,
               uploader_id, stakeholders, source_ids, source_classes, idempotency_key):
        self._ready()
        domains = sorted(set(domains))
        stakeholders = sorted(set(stakeholders))
        source_ids = sorted(set(source_ids))
        if (not case_id or len(domains) != 1 or not submitter_id or not uploader_id or
                not source_ids or any(not x for x in source_ids) or
                set(source_classes) != set(source_ids) or any(
                    x not in ("original", "open", "restricted", "personal")
                    for x in source_classes.values()) or
                len(digest_sha256) != 64 or any(
                c not in "0123456789abcdef" for c in digest_sha256)):
            raise OrgRejected("case_invalid")
        expected = {"author_id": author, "submitter_id": submitter_id,
                    "uploader_id": uploader_id, "domains": domains,
                    "stakeholders": stakeholders, "source_ids": source_ids,
                    "source_classes": source_classes}
        if self.case_registry.snapshot(case_id, digest_sha256) != expected:
            raise OrgRejected("case_evidence_missing")
        with self.database.transaction() as conn:
            self.org._actor(conn, author)
            self.org._actor(conn, submitter_id)
            self.org._actor(conn, uploader_id)
            if self.case_registry.snapshot(case_id, digest_sha256) != expected:
                raise OrgRejected("case_evidence_changed")
            prior, request_digest = self._idem(conn, author, "r29b2.create", idempotency_key,
                                               [case_id, domains, digest_sha256, submitter_id,
                                                uploader_id, stakeholders, source_ids, source_classes])
            if prior:
                return prior
            if conn.execute("SELECT 1 FROM r29b2_cases WHERE id=?", (case_id,)).fetchone():
                raise OrgRejected("case_conflict")
            conn.execute("INSERT INTO r29b2_cases VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (case_id, author, json.dumps(domains), digest_sha256,
                          "preprocessing", 1, 1, self.expert_count,
                          submitter_id, uploader_id, json.dumps(stakeholders),
                          json.dumps(source_ids), json.dumps(source_classes, sort_keys=True)))
            self._audit(conn, author, "r29b2.case.create", case_id, "preprocessing")
            result = {"case_id": case_id, "state": "preprocessing", "round": 1, "revision": 1}
            self._save(conn, author, "r29b2.create", idempotency_key, request_digest, result)
            return result

    def preprocess(self, actor, case_id, digest_sha256, revision, *, idempotency_key):
        self._ready()
        action, payload = "r29b2.preprocess", [case_id, digest_sha256, revision]
        with self.database.connection() as conn:
            case = self._case(conn, case_id)
            self._manager(conn, actor, json.loads(case["domains_json"]))
            self._registry_current(case)
            permission_snapshot = self._source_permissions(case)
            prior, _ = self._idem(conn, actor, action, idempotency_key, payload)
            if prior:
                return prior
            self._cas(case, digest_sha256, revision)
            if case["state"] != "preprocessing":
                raise OrgRejected("state_conflict")
        # Adapters receive the identical immutable digest. Test adapters have no network.
        outputs = []
        for spec in self.models:
            try:
                output = spec.adapter.preprocess(case_id, digest_sha256)
            except Exception as exc:
                raise OrgRejected("model_unavailable") from exc
            if not isinstance(output, dict) or output.get("digest_sha256") != digest_sha256:
                raise OrgRejected("model_version_mismatch")
            outputs.append((spec, _digest(output)))
        with self.database.transaction() as conn:
            case = self._case(conn, case_id)
            self._manager(conn, actor, json.loads(case["domains_json"]))
            prior, request_digest = self._idem(conn, actor, action, idempotency_key, payload)
            if prior:
                return prior
            self._cas(case, digest_sha256, revision)
            self._registry_current(case)
            if case["state"] != "preprocessing":
                raise OrgRejected("state_conflict")
            if self._source_permissions(case) != permission_snapshot:
                raise OrgRejected("source_permission_changed")
            for source_id, model_id, use_code, authority_ref, expires_at in permission_snapshot:
                conn.execute("INSERT INTO r29b2_source_permissions VALUES (?,?,?,?,?,?,?)",
                             (case_id, case["round"], source_id, model_id, use_code,
                              authority_ref, expires_at))
            for spec, output_digest in outputs:
                conn.execute("INSERT INTO r29b2_model_runs VALUES (?,?,?,?,?,?,?)",
                             (case_id, case["round"], spec.model_id, spec.mode,
                              digest_sha256, output_digest, _stamp()))
            conn.execute("UPDATE r29b2_cases SET state='assigning',revision=revision+1 WHERE id=?",
                         (case_id,))
            result = {"case_id": case_id, "state": "assigning", "round": case["round"],
                      "revision": revision + 1, "model_count": 3}
            self._audit(conn, actor, action, case_id, "three_models_complete")
            self._save(conn, actor, action, idempotency_key, request_digest, result)
            return result

    def assign(self, manager, case_id, assignments, digest_sha256, revision, *, idempotency_key):
        self._ready()
        normalized = sorted((x["actor_id"], x["domain_code"]) for x in assignments)
        payload = [case_id, normalized, digest_sha256, revision]
        with self.database.transaction() as conn:
            case = self._case(conn, case_id)
            domains = json.loads(case["domains_json"])
            self._manager(conn, manager, domains)
            self._registry_current(case)
            self._source_permissions(case)
            prior, request_digest = self._idem(conn, manager, "r29b2.assign", idempotency_key, payload)
            if prior:
                return prior
            self._cas(case, digest_sha256, revision)
            self._registry_current(case)
            if case["state"] != "assigning" or len(normalized) != case["expert_count"] or (
                    len({actor for actor, _ in normalized}) != len(normalized)):
                raise OrgRejected("assignment_invalid")
            excluded = {case["author_id"], case["submitter_id"], case["uploader_id"], manager}
            excluded.update(json.loads(case["stakeholders_json"]))
            for expert, domain in normalized:
                if expert in excluded or domain not in domains or not self._expert(
                        conn, expert, domain):
                    raise OrgRejected("assignment_invalid")
                conn.execute("INSERT INTO r29b2_assignments VALUES (?,?,?,?,?,?)",
                             (case_id, case["round"], expert, domain, manager, _stamp()))
            conn.execute("UPDATE r29b2_cases SET state='expert_review',revision=revision+1 WHERE id=?",
                         (case_id,))
            result = {"case_id": case_id, "state": "expert_review", "round": case["round"],
                      "revision": revision + 1, "assigned_count": len(normalized)}
            self._audit(conn, manager, "r29b2.assign", case_id, "assigned")
            self._save(conn, manager, "r29b2.assign", idempotency_key, request_digest, result)
            return result

    def opinion(self, expert, case_id, verdict, reason, digest_sha256, revision,
                *, conflict_declaration, idempotency_key):
        self._ready()
        if verdict not in ("approve", "reject") or not reason.strip() or conflict_declaration != "none":
            raise OrgRejected("opinion_invalid")
        payload = [case_id, verdict, reason, digest_sha256, revision, conflict_declaration]
        with self.database.transaction() as conn:
            case = self._case(conn, case_id)
            if case["digest_sha256"] != digest_sha256:
                raise OrgRejected("case_revision_conflict")
            assignment = conn.execute("SELECT domain_code FROM r29b2_assignments "
                                      "WHERE case_id=? AND round=? AND expert_id=?",
                                      (case_id, case["round"], expert)).fetchone()
            if expert == case["author_id"] or not assignment or not self._expert(
                    conn, expert, assignment["domain_code"]):
                raise OrgRejected("expert_ineligible")
            self._registry_current(case)
            self._source_permissions(case)
            prior, request_digest = self._idem(conn, expert, "r29b2.opinion", idempotency_key, payload)
            if prior:
                return prior
            self._cas(case, digest_sha256, revision)
            self._registry_current(case)
            if case["state"] != "expert_review":
                raise OrgRejected("expert_ineligible")
            conn.execute("INSERT INTO r29b2_opinions VALUES (?,?,?,?,?,?,?)",
                         (case_id, case["round"], expert, digest_sha256, verdict, reason, _stamp()))
            count = conn.execute("SELECT count(*) AS n FROM r29b2_opinions WHERE case_id=? AND round=?",
                                 (case_id, case["round"])).fetchone()["n"]
            new_state = "admin_review" if count == case["expert_count"] else "expert_review"
            updated = conn.execute(
                "UPDATE r29b2_cases SET state=?,revision=revision+1 "
                "WHERE id=? AND digest_sha256=? AND revision=? AND state='expert_review'",
                (new_state, case_id, digest_sha256, revision))
            if updated.rowcount != 1:
                # Roll back the opinion as well as the later audit/idempotency writes.
                raise OrgRejected("case_revision_conflict")
            result = {"case_id": case_id, "state": new_state, "round": case["round"],
                      "revision": revision + 1, "opinions_submitted": count,
                      "opinions_required": case["expert_count"]}
            self._audit(conn, expert, "r29b2.opinion", case_id, verdict)
            self._save(conn, expert, "r29b2.opinion", idempotency_key, request_digest, result)
            return result

    def finalize(self, admin, case_id, verdict, reason, digest_sha256, revision,
                 *, conflict_declaration, idempotency_key):
        self._ready()
        if (verdict not in ("approve", "reject", "return") or conflict_declaration != "none"
                or not reason.strip()):
            raise OrgRejected("final_invalid")
        payload = [case_id, verdict, reason, digest_sha256, revision, conflict_declaration]
        with self.database.transaction() as conn:
            case = self._case(conn, case_id)
            excluded = {case["author_id"], case["submitter_id"], case["uploader_id"]}
            excluded.update(json.loads(case["stakeholders_json"]))
            if admin in excluded or not self.org._eligible(conn, admin, "admin", "*"):
                raise OrgRejected("admin_ineligible")
            self._registry_current(case)
            self._source_permissions(case)
            prior, request_digest = self._idem(conn, admin, "r29b2.final", idempotency_key, payload)
            if prior:
                return prior
            self._cas(case, digest_sha256, revision)
            self._registry_current(case)
            if case["state"] != "admin_review":
                raise OrgRejected("admin_ineligible")
            current_permissions = self._source_permissions(case)
            recorded_permissions = conn.execute(
                "SELECT source_id,model_id,use_code,authority_ref,expires_at "
                "FROM r29b2_source_permissions WHERE case_id=? AND round=? "
                "ORDER BY source_id,model_id,use_code", (case_id, case["round"])).fetchall()
            recorded_values = [
                (row["source_id"], row["model_id"], row["use_code"],
                 row["authority_ref"], row["expires_at"])
                for row in recorded_permissions
            ]
            if sorted(current_permissions) != recorded_values:
                raise OrgRejected("source_permission_changed")
            runs = conn.execute("SELECT model_id,digest_sha256 FROM r29b2_model_runs "
                                "WHERE case_id=? AND round=?", (case_id, case["round"])).fetchall()
            if (len(runs) != 3 or {x["model_id"] for x in runs} !=
                    {x.model_id for x in self.models} or
                    any(x["digest_sha256"] != digest_sha256 for x in runs)):
                raise OrgRejected("model_version_mismatch")
            assignments = conn.execute("SELECT expert_id,domain_code FROM r29b2_assignments "
                                       "WHERE case_id=? AND round=?", (case_id, case["round"])).fetchall()
            opinions = conn.execute("SELECT expert_id,verdict,digest_sha256 FROM r29b2_opinions "
                                    "WHERE case_id=? AND round=?", (case_id, case["round"])).fetchall()
            if (len(assignments) != case["expert_count"] or len(opinions) != len(assignments) or
                    admin in {x["expert_id"] for x in assignments} or
                    any(not self._expert(conn, x["expert_id"], x["domain_code"])
                        for x in assignments) or
                    any(x["digest_sha256"] != digest_sha256 for x in opinions)):
                raise OrgRejected("expert_reviews_invalid")
            conn.execute("INSERT INTO r29b2_finals VALUES (?,?,?,?,?,?,?)",
                         (case_id, case["round"], admin, digest_sha256, verdict, reason, _stamp()))
            new_state = {"approve": "approved_internal", "reject": "rejected",
                         "return": "preprocessing"}[verdict]
            new_round = case["round"] + (1 if verdict == "return" else 0)
            conn.execute("UPDATE r29b2_cases SET state=?,round=?,revision=revision+1 WHERE id=?",
                         (new_state, new_round, case_id))
            result = {"case_id": case_id, "state": new_state, "round": new_round,
                      "revision": revision + 1, "publications": 0}
            self._audit(conn, admin, "r29b2.final", case_id, verdict)
            self._save(conn, admin, "r29b2.final", idempotency_key, request_digest, result)
            return result

    def change_version(self, author, case_id, new_digest, expected_digest, revision,
                       *, idempotency_key):
        self._ready()
        if len(new_digest) != 64 or any(c not in "0123456789abcdef" for c in new_digest):
            raise OrgRejected("case_invalid")
        with self.database.transaction() as conn:
            self.org._actor(conn, author)
            case = self._case(conn, case_id)
            if author != case["author_id"]:
                raise OrgRejected("author_ineligible")
            self._registry_current(case)
            prior, request_digest = self._idem(conn, author, "r29b2.version", idempotency_key,
                                               [case_id, new_digest, expected_digest, revision])
            if prior:
                return prior
            self._cas(case, expected_digest, revision)
            if case["state"] in ("withdrawn", "approved_internal"):
                raise OrgRejected("state_conflict")
            if new_digest == expected_digest:
                raise OrgRejected("author_ineligible")
            expected_metadata = {"author_id": case["author_id"],
                                 "submitter_id": case["submitter_id"],
                                 "uploader_id": case["uploader_id"],
                                 "domains": json.loads(case["domains_json"]),
                                 "stakeholders": json.loads(case["stakeholders_json"]),
                                 "source_ids": json.loads(case["source_ids_json"]),
                                 "source_classes": json.loads(case["source_classes_json"])}
            if self.case_registry.snapshot(case_id, new_digest) != expected_metadata:
                raise OrgRejected("case_evidence_missing")
            conn.execute("UPDATE r29b2_cases SET digest_sha256=?,state='preprocessing',"
                         "round=round+1,revision=revision+1 WHERE id=?", (new_digest, case_id))
            self._audit(conn, author, "r29b2.version", case_id, "invalidated")
            result = {"case_id": case_id, "state": "preprocessing", "round": case["round"] + 1,
                      "revision": revision + 1}
            self._save(conn, author, "r29b2.version", idempotency_key, request_digest, result)
            return result

    def withdraw(self, actor, case_id, digest_sha256, revision, *, idempotency_key):
        self._ready()
        with self.database.transaction() as conn:
            self.org._actor(conn, actor)
            case = self._case(conn, case_id)
            if actor != case["author_id"]:
                raise OrgRejected("withdraw_forbidden")
            prior, request_digest = self._idem(conn, actor, "r29b2.withdraw", idempotency_key,
                                               [case_id, digest_sha256, revision])
            if prior:
                return prior
            self._cas(case, digest_sha256, revision)
            if case["state"] in ("withdrawn", "approved_internal"):
                raise OrgRejected("withdraw_forbidden")
            conn.execute("UPDATE r29b2_cases SET state='withdrawn',revision=revision+1 WHERE id=?",
                         (case_id,))
            self._audit(conn, actor, "r29b2.withdraw", case_id, "withdrawn")
            result = {"case_id": case_id, "state": "withdrawn", "round": case["round"],
                      "revision": revision + 1}
            self._save(conn, actor, "r29b2.withdraw", idempotency_key, request_digest, result)
            return result

    def detail(self, actor, case_id):
        self._ready()
        with self.database.connection() as conn:
            case = self._case(conn, case_id)
            domains = json.loads(case["domains_json"])
            assigned = conn.execute("SELECT expert_id,domain_code FROM r29b2_assignments "
                                    "WHERE case_id=? AND round=? ORDER BY expert_id",
                                    (case_id, case["round"])).fetchall()
            expert_allowed = (case["state"] != "withdrawn" and any(
                x["expert_id"] == actor and self._expert(conn, actor, x["domain_code"])
                for x in assigned))
            allowed = (actor == case["author_id"] or expert_allowed or
                       self.org._eligible(conn, actor, "admin", "*") or
                       all(self.org.authority.may_manage(actor, "assign", x) for x in domains))
            if not allowed:
                raise OrgRejected("hidden")
            opinions = conn.execute("SELECT expert_id,verdict FROM r29b2_opinions "
                                    "WHERE case_id=? AND round=? ORDER BY expert_id",
                                    (case_id, case["round"])).fetchall()
            if case["state"] == "expert_review":
                # Do not let later experts see earlier opinions while voting.
                opinions = [x for x in opinions if x["expert_id"] == actor]
            return {"case_id": case_id, "digest_sha256": case["digest_sha256"],
                    "domains": domains, "primary_domain": domains[0],
                    "state": case["state"], "round": case["round"],
                    "revision": case["revision"], "model_count": conn.execute(
                        "SELECT count(*) AS n FROM r29b2_model_runs WHERE case_id=? AND round=?",
                        (case_id, case["round"])).fetchone()["n"],
                    "assignments": [dict(x) for x in assigned],
                    "opinions": [dict(x) for x in opinions], "publications": 0}

    def queue(self, actor):
        self._ready()
        with self.database.connection() as conn:
            self.org._actor(conn, actor)
            rows = conn.execute("SELECT id FROM r29b2_cases ORDER BY id").fetchall()
        result = []
        for row in rows:
            try:
                item = self.detail(actor, row["id"])
            except OrgRejected:
                continue
            result.append({"case_id": item["case_id"], "state": item["state"],
                           "round": item["round"], "revision": item["revision"]})
        return {"items": result, "next_cursor": None}
