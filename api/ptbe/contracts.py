from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


RELATION_TYPES = [
    {"code": "HAS_COMPONENT", "forward_label": "包含部件", "inverse_label": "是其组成部分"},
    {"code": "USES_MATERIAL", "forward_label": "使用材料", "inverse_label": "可用于"},
    {"code": "PRODUCED_BY_PROCESS", "forward_label": "可由工序产出", "inverse_label": "可产出"},
    {"code": "USES_INPUT", "forward_label": "可使用原料", "inverse_label": "可作为原料"},
    {"code": "OBTAINED_BY_PROCESS", "forward_label": "可由过程取得", "inverse_label": "可取得"},
    {"code": "USES_EQUIPMENT", "forward_label": "使用设备", "inverse_label": "可用于"},
    {"code": "INVOLVES_ROLE", "forward_label": "涉及岗位", "inverse_label": "参与"},
    {"code": "APPLIES_TO", "forward_label": "适用于", "inverse_label": "适用对象包括"},
    {"code": "REQUIRES_SKILL", "forward_label": "需要技能", "inverse_label": "可用于"},
    {"code": "USES_TOOL", "forward_label": "使用工具", "inverse_label": "可用于"},
]

CONCEPT_TYPES = ["general", "object", "material", "process", "equipment", "role", "service", "method", "term"]


class ContentSegment(StrictModel):
    text: str
    policy_code: str


class SourceCitation(StrictModel):
    reference_type: str
    reference_value: str
    locator_type: str
    locator_value: str


class Source(StrictModel):
    code: str = Field(min_length=1)
    source_type: str
    title: str
    creator: str
    identifier: str
    locator: str
    accessed_at: str
    license: str
    use_conditions: str
    verification_status: Literal["candidate", "verified"]
    citation: Optional[SourceCitation] = None


class Category(StrictModel):
    code: str
    taxonomy_code: Literal["discipline", "life"]
    parent_code: Optional[str] = None
    title: str
    op: Literal["upsert", "archive"] = "upsert"


class Concept(StrictModel):
    code: str
    title: str
    type_code: Literal["general", "object", "material", "process", "equipment", "role", "service", "method", "term"] = "general"
    summary: str
    body: str
    domain_codes: list[str]
    required_level: int = Field(ge=1, le=3)
    content_policy_code: Optional[str] = None
    segments: list[ContentSegment] = Field(default_factory=list)
    breadth: Optional[str] = None
    depth: Optional[str] = None
    knowledge_value: Optional[str] = None
    acquisition_difficulty: Optional[str] = None
    comprehension_difficulty: Optional[str] = None
    professionalism: Optional[str] = None
    audience: list[str] = Field(default_factory=list)
    source_codes: list[str] = Field(min_length=1)
    op: Literal["upsert", "archive"] = "upsert"


class Placement(StrictModel):
    concept_code: str
    category_code: str
    op: Literal["upsert", "archive"] = "upsert"


class Relation(StrictModel):
    code: str
    from_code: str
    to_code: str
    type_code: Literal[
        "HAS_COMPONENT", "USES_MATERIAL", "PRODUCED_BY_PROCESS", "USES_INPUT",
        "OBTAINED_BY_PROCESS", "USES_EQUIPMENT", "INVOLVES_ROLE", "APPLIES_TO",
        "REQUIRES_SKILL", "USES_TOOL"]
    scope: str
    evidence_source_codes: list[str] = Field(min_length=1)
    op: Literal["upsert", "archive"] = "upsert"


class Manifest(StrictModel):
    schema_version: Literal[1]
    relation_vocabulary_version: Literal[1]
    package_id: str
    package_version: str
    base_package_version: Optional[str] = None
    base_package_id: Optional[str] = None
    base_digest_sha256: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    policy_version: str
    digest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    review_evidence_refs: list[str]
    review_decision_refs: list[str] = Field(default_factory=list)
    files_sha256: dict[str, str]

    @model_validator(mode="after")
    def paired_baseline(self):
        fields = (self.base_package_id, self.base_digest_sha256)
        if any(fields) and (not all(fields) or not self.base_package_version):
            raise ValueError("baseline_pair_incomplete")
        return self


class ProposalCreate(StrictModel):
    concept_id: str
    expected_revision_id: str
    title: str = Field(min_length=1)
    body: str = Field(min_length=1)
    evidence_refs: list[str] = Field(min_length=1)


class Decision(StrictModel):
    expected_revision_id: str
    decision: Literal["approve", "reject"]
    reason: str = Field(min_length=1)
    evidence_refs: list[str] = Field(min_length=1)


class Transition(StrictModel):
    expected_revision_id: str
