from typing import Generic, Literal, Optional, TypeVar
from pydantic import BaseModel
from pydantic import Field


ItemT = TypeVar("ItemT")


class Page(BaseModel, Generic[ItemT]):
    items: list[ItemT]
    next_cursor: Optional[str] = None


class QualificationView(BaseModel):
    domain_code: str
    level: int
    expires_at: Optional[str] = None


class AccountView(BaseModel):
    id: str
    status: str
    read_level: str
    domain_qualifications: list[str]
    capabilities: list[str]
    auth_epoch: int


class MeView(BaseModel):
    account: AccountView


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


class ActivateRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    challenge: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=12, max_length=1024)


class ResendActivationRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class ActivationView(BaseModel):
    activated: bool


class ResendActivationView(BaseModel):
    accepted: bool


class LogoutView(BaseModel):
    logged_out: bool


class TaxonomyView(BaseModel):
    kind: Literal["life", "discipline"]
    title: str
    root_category_id: str


class CategoryView(BaseModel):
    category_id: str
    code: str
    title: str
    parent_id: Optional[str]
    sort_key: int
    visible_child_count: int
    capabilities: list[str]


class AncestorView(BaseModel):
    id: str
    title: str


class CategoryDetail(CategoryView):
    ancestors: list[AncestorView]


class PlacementView(BaseModel):
    category_id: str
    category_title: str
    kind: Literal["life", "discipline"]


class BodySegmentView(BaseModel):
    text: str


class SourceView(BaseModel):
    label: str


class ConceptView(BaseModel):
    concept_id: str
    revision_id: str
    title: str
    type_code: str
    visible_summary: str
    body_segments: list[BodySegmentView]
    placements: list[PlacementView]
    sources: list[SourceView]
    policy_label: str
    capabilities: list[str]


class SearchResult(ConceptView):
    matched_paths: list[str]


class RelationTarget(BaseModel):
    concept_id: str
    title: str


class RelationView(BaseModel):
    relation_id: str
    from_concept_id: str
    to_concept_id: str
    type_code: str
    direction: Literal["out", "in"]
    label: str
    target: RelationTarget
    scope: str
    evidence: str


class ProposalView(BaseModel):
    proposal_id: str
    concept_id: str
    state: str
    revision_id: str
    content_hash: str
    published_revision_id: Optional[str] = None


class HealthView(BaseModel):
    status: Literal["ok"]
