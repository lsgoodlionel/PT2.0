"""Build a single internal version-scope recommendation from the review queue."""
import hashlib
import json
import re

from .domain import now
from .kb_review import begin_staged_review


def one(rows, field, value):
    matches = [row for row in rows if row.get(field) == value]
    if len(matches) != 1:
        raise ValueError("缺少唯一的待裁项或来源矩阵记录")
    return matches[0]


def generate(queue, matrix, key, outline, evidence=None):
    pool = [row for row in queue if row["partition"] == "12_uncoded_philosophy_proposals"]
    row = one(pool, "proposal_key_not_stable_code", key)
    item = one(matrix, "proposal_key", key)
    if row["stable_code"] or item["stable_code"] or row["included_in_locked_denominator"]:
        raise ValueError("仅接收尚未编码、未计入覆盖的提案")
    if row["professional_group"] != "philosophy_humanities":
        raise ValueError("缺少专业审核领域映射")
    sources = row["evidence_locator_or_gap"]
    if not sources or sources != item["source_locators"]:
        raise ValueError("来源登记不一致")
    lines = outline.splitlines()
    for source in sources:
        if source.get("role") == "independent_narrow_fact_check_not_primary_text":
            refs = evidence.get("references", {}) if evidence else {}
            if not any(ref.get("url", "").startswith("https://") and ref["url"] == source.get("url")
                       and ref.get("locator") == source["locator"] for ref in refs.values()):
                raise ValueError("未核对外部来源与章节")
            continue
        span = re.fullmatch(r"哲学\.md (\d+(?:[–-]\d+)?(?:,\s*\d+(?:[–-]\d+)?)*) 行", source["locator"])
        if not span:
            raise ValueError("无法核验行定位")
        anchors = evidence["anchors"] if evidence else [item["title"]]
        passages = []
        for first, last in re.findall(r"(\d+)(?:[–-](\d+))?", span[1]):
            start, end = int(first), int(last or first)
            if not 1 <= start <= end <= len(lines):
                raise ValueError("定位超出大纲范围")
            passage = "\n".join(lines[start-1:end])
            if not any(anchor and anchor in passage for anchor in anchors):
                raise ValueError("所列段落未命中条目")
            passages.append(passage)
        if not all(anchor and any(anchor in part for part in passages) for anchor in anchors):
            raise ValueError("定位未命中条目")
    reasons = []
    if all(s["role"] == "local_unverified_outline" for s in sources):
        reasons.append("现有证据只证明本地提纲列有这个条目，尚缺独立来源支持其作为本版节点。")
    if row["rights_status"] == "local_S1_author_version_and_reuse_unconfirmed":
        reasons.append("提纲的作者、版本和复用权尚待核实。")
    parent = row["parent_or_endpoint"]
    if parent != item["parent_ref"]:
        raise ValueError("父项记录不一致")
    if parent.startswith("proposal:"):
        parent_item = one(matrix, "row_id", parent)
        if not parent_item["stable_code"]:
            reasons.append(f'拟归属的“{parent_item["title"]}”也没有稳定码，父子关系尚待审定。')
    if evidence:
        if (evidence["key"] != key or evidence["parent"] != parent or
                evidence["page_type"] != item["page_type"] or not evidence["relations"]):
            raise ValueError("对象身份、页面类型或思想关系与证据不符")
        references = evidence["references"]
        for relation in evidence["relations"]:
            if not relation["text"] or not references.get(relation["ref"], {}).get("url", "").startswith("https://"):
                raise ValueError("每条关系需要可追溯的学术来源")
        parent_title = one(matrix, "row_id", parent)["title"]
        return {"key": key, "title": item["title"], "revision": "lineage-1",
                "recommendation": "纳入本版试用结构", "reasons": [
                    f'大纲中能定位到“{item["title"]}”，条目边界明确，可作为{evidence["kind"]}独立阅读。',
                    f'候选父项为“{parent_title}”。下列学术资料支持其思想归属及相关主题。',
                    "本次采用原创概述与来源定位。正式编码、原文复用和对外发布仍需单独审定。"],
                "question": "请核对条目边界、思想关系及每条关系的来源。",
                "relations": evidence["relations"], "references": references,
                "locators": [s["locator"] for s in sources], "domain_codes": ["S01"],
                "pool_size": len(pool), "source_sha256": hashlib.sha256(outline.encode()).hexdigest()}
    if not reasons or row["current_recommendation"] != "next_version_uncoded_identity_and_parent_review":
        raise ValueError("证据与既定裁定条件不足，需另行审题")
    return {"key": key, "title": item["title"], "recommendation": "本版暂不纳入",
            "reasons": reasons, "question": row["minimal_named_question"],
            "locators": [s["locator"] for s in sources], "domain_codes": ["S01"],
            "pool_size": len(pool), "source_sha256": hashlib.sha256(outline.encode()).hexdigest()}


def stage(db, draft, editor, *, kind="scope_proposal"):
    if kind not in {"scope_proposal", "edge_proposal"}:
        raise ValueError("未知审核对象")
    body = json.dumps(draft, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(body.encode()).hexdigest()
    pid = ("edge-" if kind == "edge_proposal" else "scope-") + draft["key"]
    if draft.get("revision"):
        pid += "-" + draft["revision"]
    with db.transaction() as conn:
        result = conn.execute("INSERT INTO kb_staging_packages VALUES (?,?,?,?,?) ON CONFLICT(package_id) DO NOTHING",
                              (pid, digest, json.dumps({"package_version": "scope-trial", "digest_sha256": digest}),
                               "candidate_unreviewed", now()))
        if result.rowcount:
            conn.execute("INSERT INTO kb_staging_records VALUES (?,?,?,?,?)",
                         (pid, kind, 1, draft["key"], body))
        begin_staged_review(conn, pid, editor, digest)
    return pid
