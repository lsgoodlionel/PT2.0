export type TaxonomyKind = 'life' | 'discipline'
export type Direction = 'out' | 'in' | 'both'
export type Scenario = 'anonymous' | 'l1' | 'l3' | 'expired'

export interface ApiErrorBody {
  error: { code: string; message: string; request_id: string; details: Record<string, unknown>; retryable: boolean }
}

export interface Category {
  category_id: string
  code: string
  title: string
  parent_id: string | null
  sort_key: number
  visible_child_count: number
  capabilities: string[]
}
export interface CategoryDetail extends Category { ancestors: { id: string; title: string }[] }

export interface Taxonomy { kind: TaxonomyKind; title: string; root_category_id: string }
export interface ConceptPlacement { category_id: string; category_title: string; kind: TaxonomyKind }
export interface Concept {
  concept_id: string
  revision_id: string
  title: string
  type_code: string
  visible_summary: string
  body_segments: { text: string }[]
  placements: ConceptPlacement[]
  sources: { label: string }[]
  policy_label: string
  capabilities: string[]
}
export interface Relation {
  relation_id: string
  from_concept_id: string
  to_concept_id: string
  type_code: string
  direction: 'out' | 'in'
  label: string
  target: { concept_id: string; title: string }
  scope: string
  evidence: string
}
export interface Page<T> { items: T[]; next_cursor: string | null }
export interface Me { account: { id: string; status: string; read_level: string; domain_qualifications: string[]; capabilities: string[]; auth_epoch: number } }

export interface PackageDecision { stage: string; domain_code: string; actor_id: string; decision: string }
export interface PackageOps {
  package_id: string
  digest_sha256: string
  state: string
  domains: string[]
  decisions: PackageDecision[]
  publications: number
}
export interface PackageDecisionInput {
  expected_digest: string
  decision: 'approve' | 'reject'
  reason: string
  evidence_refs: string[]
}
export interface PreviewChangeSet { added: string[]; updated: string[]; archived: string[]; unchanged: string[] }
export interface SourceLicenseAssessment {
  source_code: string
  status: 'unresolved' | 'declared_unverified'
  reason_codes: string[]
  use_scope_declared: boolean
}
export interface PackagePreview {
  package_id: string
  digest_sha256: string
  base_package_version: string | null
  base_package_id: string | null
  base_digest_sha256: string | null
  baseline_package_id: string | null
  can_compare: boolean
  lineage_verified: boolean
  changes: Record<string, PreviewChangeSet>
  version_conflicts: string[]
  data_gaps: string[]
  source_license_assessments: SourceLicenseAssessment[]
  publishable: boolean
}
