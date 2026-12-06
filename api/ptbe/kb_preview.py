"""Read-only candidate change preview from isolated staging snapshots."""
import json


KINDS = ("categories", "sources", "concepts", "placements", "relations")
UNRESOLVED_LICENSE_VALUES = frozenset({
    "", "unconfirmed", "unknown", "pending", "not_confirmed", "tbd",
    "to_be_confirmed", "未确认", "待确认", "未核实", "待核验", "未知",
})


def assess_source_license(source):
    """Package declarations never constitute a server-verified usage grant."""
    license_value = (source.get("license") or "").strip().casefold()
    conditions = (source.get("use_conditions") or "").strip().casefold()
    reasons = []
    if license_value in UNRESOLVED_LICENSE_VALUES:
        reasons.append("source_license_unconfirmed")
    if conditions in UNRESOLVED_LICENSE_VALUES:
        reasons.append("source_use_scope_unconfirmed")
    if reasons:
        status = "unresolved"
    else:
        status = "declared_unverified"
        reasons.append("source_license_evidence_unverified")
    return {"source_code": source["code"], "status": status, "reason_codes": reasons,
            "use_scope_declared": conditions not in UNRESOLVED_LICENSE_VALUES}


def _key(kind, item):
    if kind == "placements":
        return item["concept_code"] + "|" + item["category_code"]
    return item["code"]


def _records(conn, package_id, kind):
    return {_key(kind, item): item for row in conn.execute(
        "SELECT payload_json FROM kb_staging_records WHERE package_id=? AND kind=?",
        (package_id, kind)) for item in [json.loads(row["payload_json"])]}


def _manifest(conn, package_id):
    row = conn.execute("SELECT manifest_json,digest_sha256 FROM kb_staging_packages WHERE package_id=?",
                       (package_id,)).fetchone()
    return (json.loads(row["manifest_json"]), row["digest_sha256"]) if row else None


def _baseline(conn, candidate, explicit_id):
    expected_version = candidate.get("base_package_version")
    expected_id = candidate.get("base_package_id")
    expected_digest = candidate.get("base_digest_sha256")
    if expected_id and explicit_id and explicit_id != expected_id:
        return None, "baseline_id_conflict", False
    if expected_id:
        baseline = _manifest(conn, expected_id)
        if not baseline:
            return None, "baseline_missing", False
        if baseline[0]["package_version"] != expected_version:
            return None, "baseline_version_conflict", False
        if baseline[1] != expected_digest:
            return None, "baseline_digest_conflict", False
        return expected_id, None, True
    if explicit_id:
        baseline = _manifest(conn, explicit_id)
        if not baseline:
            return None, "baseline_missing", False
        if baseline[0]["package_version"] != expected_version:
            return None, "baseline_version_conflict", False
        return explicit_id, None, False
    if expected_version is None:
        return None, None, False
    matches = [row["package_id"] for row in conn.execute(
        "SELECT package_id,manifest_json FROM kb_staging_packages")
        if json.loads(row["manifest_json"])["package_version"] == expected_version]
    if not matches:
        return None, "baseline_missing", False
    if len(matches) > 1:
        return None, "baseline_ambiguous", False
    return matches[0], None, False


def preview_staged(database, package_id, baseline_id=None):
    with database.connection() as conn:
        staged = _manifest(conn, package_id)
        if not staged:
            return None
        candidate, digest = staged
        result = {"package_id": package_id, "digest_sha256": digest,
                  "base_package_version": candidate.get("base_package_version"),
                  "base_package_id": candidate.get("base_package_id"),
                  "base_digest_sha256": candidate.get("base_digest_sha256"),
                  "baseline_package_id": None, "can_compare": False,
                  "lineage_verified": False,
                  "changes": {kind: {action: [] for action in
                               ("added", "updated", "archived", "unchanged")} for kind in KINDS},
                  "version_conflicts": [], "data_gaps": [],
                  "source_license_assessments": [], "publishable": False}
        if digest != candidate["digest_sha256"]:
            result["version_conflicts"].append("candidate_digest_changed")
            return result
        if baseline_id == package_id:
            result["version_conflicts"].append("baseline_self_reference")
            return result
        base_id, conflict, lineage_verified = _baseline(conn, candidate, baseline_id)
        if conflict:
            result["version_conflicts"].append(conflict)
            result["data_gaps"].append("baseline_unavailable_for_diff")
        else:
            result["baseline_package_id"] = base_id
            result["can_compare"] = True
            result["lineage_verified"] = lineage_verified
            if base_id and not lineage_verified:
                result["data_gaps"].append("baseline_lineage_unverified")
            for kind in KINDS:
                current = _records(conn, package_id, kind)
                baseline = _records(conn, base_id, kind) if base_id else {}
                for code, item in current.items():
                    if item.get("op") == "archive":
                        if code in baseline:
                            result["changes"][kind]["archived"].append(code)
                        else:
                            result["data_gaps"].append(f"archive_target_missing:{kind}:{code}")
                    elif code not in baseline:
                        result["changes"][kind]["added"].append(code)
                    elif item != baseline[code]:
                        result["changes"][kind]["updated"].append(code)
                    else:
                        result["changes"][kind]["unchanged"].append(code)
                for code in baseline.keys() - current.keys():
                    result["data_gaps"].append(f"baseline_code_omitted_without_archive:{kind}:{code}")
                for action in result["changes"][kind]:
                    result["changes"][kind][action].sort()
                for action in ("added", "updated", "archived"):
                    for code in result["changes"][kind][action]:
                        if kind == "concepts":
                            head = conn.execute("SELECT published_revision_id FROM concepts WHERE id=?", (code,)).fetchone()
                        elif kind == "categories":
                            head = conn.execute("SELECT id FROM categories WHERE code=?", (code,)).fetchone()
                        else:
                            head = None
                        if head:
                            result["version_conflicts"].append(f"public_head_without_expected_version:{kind}:{code}")
        sources = _records(conn, package_id, "sources")
        for code, source in sources.items():
            if source.get("verification_status") != "verified":
                result["data_gaps"].append(f"source_unverified:{code}")
            assessment = assess_source_license(source)
            result["source_license_assessments"].append(assessment)
            for reason in assessment["reason_codes"]:
                result["data_gaps"].append(f"{reason}:{code}")
        result["source_license_assessments"].sort(key=lambda item: item["source_code"])
        if not candidate.get("review_decision_refs"):
            result["data_gaps"].append("formal_review_decisions_missing")
        if "unapproved" in candidate.get("policy_version", ""):
            result["data_gaps"].append("policy_unapproved")
        result["version_conflicts"].sort()
        result["data_gaps"].sort()
        return result
