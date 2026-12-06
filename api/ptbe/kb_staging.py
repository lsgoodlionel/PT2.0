"""Candidate KB preflight and isolated staging. No public write path is exposed."""
import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .contracts import Category, Concept, Manifest, Placement, Relation, Source, RELATION_TYPES
from .db import Database


CORE = {"categories": Category, "sources": Source, "concepts": Concept,
        "placements": Placement, "relations": Relation}
NDJSON = tuple(CORE) + ("classification", "relation-evidence")
JSON_FILES = ("entry-evidence", "relation-vocabulary")
FILES = {f"{name}.ndjson" for name in NDJSON} | {f"{name}.json" for name in JSON_FILES}
MAX_FILE_BYTES = 20_000_000


class PackageRejected(ValueError):
    pass


def _load_file(path, name):
    file = path / name
    if file.is_symlink() or not file.is_file() or file.stat().st_size > MAX_FILE_BYTES:
        raise PackageRejected(f"invalid_file:{name}")
    return file.read_bytes()


def _unique(rows, key, kind):
    values = [row[key] for row in rows]
    if len(set(values)) != len(values):
        raise PackageRejected(f"duplicate_code:{kind}")
    return set(values)


def preflight(package_dir):
    """Read-only integrity, schema and reference check; returns parsed candidate data."""
    path = Path(package_dir)
    try:
        manifest = Manifest.model_validate_json(_load_file(path, "manifest.json"))
        if set(manifest.files_sha256) != FILES:
            raise PackageRejected("file_list_mismatch")
        if (manifest.review_evidence_refs or manifest.review_decision_refs or
                "candidate" not in manifest.package_version or
                "unapproved" not in manifest.policy_version):
            raise PackageRejected("candidate_boundary_invalid")
        blobs = {}
        for name in sorted(FILES):
            blobs[name] = _load_file(path, name)
            if hashlib.sha256(blobs[name]).hexdigest() != manifest.files_sha256[name]:
                raise PackageRejected(f"file_hash_mismatch:{name}")
        material = "".join(f"{name}:{manifest.files_sha256[name]}\n" for name in sorted(FILES))
        if hashlib.sha256(material.encode()).hexdigest() != manifest.digest_sha256:
            raise PackageRejected("manifest_digest_mismatch")
        rows = {}
        for kind in NDJSON:
            rows[kind] = [json.loads(line) for line in blobs[f"{kind}.ndjson"].splitlines() if line.strip()]
        for kind in JSON_FILES:
            rows[kind] = json.loads(blobs[f"{kind}.json"])
        for kind, model in CORE.items():
            rows[kind] = [model.model_validate(row).model_dump(mode="json") for row in rows[kind]]
        categories = _unique(rows["categories"], "code", "categories")
        sources = _unique(rows["sources"], "code", "sources")
        concepts = _unique(rows["concepts"], "code", "concepts")
        relations = _unique(rows["relations"], "code", "relations")
        parents = {row["code"]: row["parent_code"] for row in rows["categories"]}
        for code in categories:
            seen, current = set(), code
            while current is not None:
                if current not in categories or current in seen:
                    raise PackageRejected("invalid_category_parent_or_cycle")
                seen.add(current)
                current = parents[current]
        placements = [(row["concept_code"], row["category_code"]) for row in rows["placements"]]
        if len(set(placements)) != len(placements) or any(c not in concepts or p not in categories for c, p in placements):
            raise PackageRejected("invalid_placement")
        by_source = {row["code"]: row for row in rows["sources"]}
        for row in rows["sources"]:
            citation = row.get("citation") or {}
            if (row["verification_status"] != "candidate" or
                    citation.get("reference_value") != row["identifier"] or
                    citation.get("locator_value") != row["locator"]):
                raise PackageRejected("source_citation_invalid")
        for row in rows["concepts"]:
            if not set(row["source_codes"]) <= sources:
                raise PackageRejected("concept_source_missing")
            if not row["content_policy_code"] or not row["segments"] or any(
                    segment["policy_code"] != row["content_policy_code"] for segment in row["segments"]):
                raise PackageRejected("concept_policy_invalid")
            if any(not row.get(key) for key in ("breadth", "depth", "knowledge_value",
                    "acquisition_difficulty", "comprehension_difficulty", "professionalism", "audience")):
                raise PackageRejected("classification_missing")
        classifications = {row["concept_code"]: row for row in rows["classification"]}
        if len(classifications) != len(rows["classification"]) or set(classifications) != concepts:
            raise PackageRejected("classification_coverage_invalid")
        for row in rows["concepts"]:
            if classifications[row["code"]].get("policy_code") != row["content_policy_code"]:
                raise PackageRejected("classification_policy_invalid")
        vocabulary = rows["relation-vocabulary"]
        if (vocabulary.get("version") != manifest.relation_vocabulary_version or
                vocabulary.get("status") != "candidate_for_kb_review" or
                vocabulary.get("types") != RELATION_TYPES):
            raise PackageRejected("relation_vocabulary_drift")
        by_relation = {row["code"]: row for row in rows["relations"]}
        for row in rows["relations"]:
            if (row["from_code"] not in concepts or row["to_code"] not in concepts or
                    not set(row["evidence_source_codes"]) <= sources):
                raise PackageRejected("relation_reference_invalid")
        evidence = {row["relation_code"]: row for row in rows["relation-evidence"]}
        if len(evidence) != len(rows["relation-evidence"]) or set(evidence) != relations:
            raise PackageRejected("relation_evidence_coverage_invalid")
        for code, item in evidence.items():
            refs = item.get("source_refs", [])
            if not refs or {ref.get("source_code") for ref in refs} != set(by_relation[code]["evidence_source_codes"]):
                raise PackageRejected("relation_evidence_invalid")
            if any(ref.get("source_code") not in by_source or
                   ref.get("locator") != by_source[ref["source_code"]]["locator"] for ref in refs):
                raise PackageRejected("relation_evidence_locator_invalid")
        entries = rows["entry-evidence"]
        if (not isinstance(entries, list) or
                [row.get("entry") for row in entries] != [f"A{i:02d}" for i in range(1, 9)]):
            raise PackageRejected("entry_coverage_invalid")
        for row in entries:
            relation = by_relation.get(row.get("relation_code"))
            if (not relation or row.get("source_code") not in relation["evidence_source_codes"] or
                    row.get("life_l1_code") not in categories or row.get("subject_l1_code") not in categories or
                    row.get("review_status") != "candidate" or not row.get("inverse_label")):
                raise PackageRejected("entry_reference_invalid")
        return manifest, rows
    except PackageRejected:
        raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise PackageRejected(f"package_invalid:{type(exc).__name__}") from exc


def stage(database, package_dir):
    manifest, rows = preflight(package_dir)
    with database.transaction() as conn:
        prior = conn.execute("SELECT digest_sha256,manifest_json FROM kb_staging_packages WHERE package_id=?",
                             (manifest.package_id,)).fetchone()
        if prior:
            if prior["digest_sha256"] != manifest.digest_sha256:
                raise PackageRejected("package_id_digest_conflict")
            if json.loads(prior["manifest_json"]) != manifest.model_dump():
                raise PackageRejected("package_id_manifest_conflict")
            return {"package_id": manifest.package_id, "digest_sha256": manifest.digest_sha256,
                    "state": "candidate_unreviewed", "created": False, "counts": {kind: len(rows[kind]) for kind in CORE}}
        if manifest.base_package_id:
            if manifest.base_package_id == manifest.package_id:
                raise PackageRejected("baseline_self_reference")
            baseline = conn.execute("SELECT digest_sha256,manifest_json FROM kb_staging_packages WHERE package_id=?",
                                    (manifest.base_package_id,)).fetchone()
            if not baseline:
                raise PackageRejected("baseline_missing")
            if json.loads(baseline["manifest_json"])["package_version"] != manifest.base_package_version:
                raise PackageRejected("baseline_version_conflict")
            if baseline["digest_sha256"] != manifest.base_digest_sha256:
                raise PackageRejected("baseline_digest_conflict")
        conn.execute("INSERT INTO kb_staging_packages(package_id,digest_sha256,manifest_json,state,created_at) "
                     "VALUES (?,?,?,?,?)", (manifest.package_id, manifest.digest_sha256,
                     manifest.model_dump_json(), "candidate_unreviewed", datetime.now(timezone.utc).isoformat()))
        for kind in NDJSON + JSON_FILES:
            items = rows[kind] if isinstance(rows[kind], list) else [rows[kind]]
            for ordinal, item in enumerate(items):
                conn.execute("INSERT INTO kb_staging_records(package_id,kind,ordinal,code,payload_json) VALUES (?,?,?,?,?)",
                             (manifest.package_id, kind, ordinal, item.get("code") if isinstance(item, dict) else None,
                              json.dumps(item, ensure_ascii=False, sort_keys=True)))
    return {"package_id": manifest.package_id, "digest_sha256": manifest.digest_sha256,
            "state": "candidate_unreviewed", "created": True, "counts": {kind: len(rows[kind]) for kind in CORE}}


def assert_publishable(database, package_id):
    with database.connection() as conn:
        row = conn.execute("SELECT state FROM kb_staging_packages WHERE package_id=?", (package_id,)).fetchone()
    if not row:
        raise PackageRejected("staged_package_missing")
    # No package-scoped server review entities or publish transaction exist yet.
    raise PackageRejected("server_package_reviews_missing_publication_blocked")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "stage", "preview", "check-publish"))
    parser.add_argument("package", help="candidate directory for preflight/stage, or staged package ID for preview/check-publish")
    parser.add_argument("--baseline-id", help="staged baseline package ID for read-only preview")
    args = parser.parse_args()
    try:
        if args.action == "preflight":
            manifest, rows = preflight(args.package)
            result = {"package_id": manifest.package_id, "digest_sha256": manifest.digest_sha256,
                      "state": "candidate_unreviewed", "counts": {kind: len(rows[kind]) for kind in CORE}}
        else:
            database = Database(os.environ.get("PTBE_DATABASE_URL") or
                                os.environ.get("PTBE_DATABASE", "./.local/ptbe.sqlite3"))
            if args.action == "stage":
                result = stage(database, args.package)
            elif args.action == "preview":
                from .kb_preview import preview_staged
                result = preview_staged(database, args.package, args.baseline_id)
                if result is None:
                    raise PackageRejected("staged_package_missing")
            else:
                result = assert_publishable(database, args.package)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    except PackageRejected as exc:
        print(json.dumps({"status": "rejected", "reason": str(exc)}, ensure_ascii=False))
        raise SystemExit(2)


if __name__ == "__main__":
    main()
