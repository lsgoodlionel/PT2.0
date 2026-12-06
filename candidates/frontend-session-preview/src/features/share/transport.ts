import { ApiError, get, write } from '../../api/client'
import { isMock } from '../../api/mode'
import type { Scenario } from '../../api/types'
import { readSyntheticGrant } from './authorMock'

// Reader data has its own contract. Never construct it from the owner's tree response.
export interface SharedNode {
  id: string
  parent_id: string | null
  title: string
  sort_key: number
  concept_id: string | null
  snapshot_revision_id: string | null
  reference_unavailable: boolean
}
export interface SharedSnapshot {
  schema_version: 1
  share_id: string
  tree_version: number
  branch_root_id: string
  allow_view: boolean
  allow_copy: boolean
  allow_export: boolean
  expires_at?: string | null
  nodes: SharedNode[]
}
export interface CopiedTree { tree_id: string; root_node_id: string; version: number }

function unavailable(status = 404): ApiError {
  return new ApiError(status, { error: { code: 'RESOURCE_NOT_FOUND', message: '资源不存在', request_id: '', details: {}, retryable: false } })
}
function validate(value: SharedSnapshot, expectedId: string): SharedSnapshot {
  if (value?.schema_version !== 1 || value.share_id !== expectedId || !Number.isInteger(value.tree_version) || value.tree_version < 1 ||
    typeof value.branch_root_id !== 'string' || value.allow_view !== true || typeof value.allow_copy !== 'boolean' || typeof value.allow_export !== 'boolean' ||
    !Array.isArray(value.nodes) || !value.nodes.length || value.nodes[0]?.id !== value.branch_root_id || value.nodes[0]?.parent_id !== null ||
    !value.nodes.every((node) => typeof node.id === 'string' && typeof node.title === 'string' && (node.parent_id === null || typeof node.parent_id === 'string') &&
      Number.isInteger(node.sort_key) && (node.concept_id === null || typeof node.concept_id === 'string') &&
      (node.snapshot_revision_id === null || typeof node.snapshot_revision_id === 'string') && typeof node.reference_unavailable === 'boolean' &&
      !('note' in node) && !('canvas_x' in node) && !('canvas_y' in node))) {
    throw new ApiError(502, { error: { code: 'CONTRACT_MISMATCH', message: '分享响应与当前接口版本不一致', request_id: '', details: {}, retryable: false } })
  }
  return {
    schema_version: 1, share_id: value.share_id, tree_version: value.tree_version,
    branch_root_id: value.branch_root_id, allow_view: true, allow_copy: value.allow_copy,
    allow_export: value.allow_export, expires_at: value.expires_at,
    nodes: value.nodes.map((node) => ({
      id: node.id, parent_id: node.parent_id, title: node.title, sort_key: node.sort_key,
      concept_id: node.concept_id, snapshot_revision_id: node.snapshot_revision_id,
      reference_unavailable: node.reference_unavailable,
    })),
  }
}

const fixture: SharedSnapshot = {
  schema_version: 1, share_id: 'synthetic-share-v1', tree_version: 3, branch_root_id: 'synthetic-root',
  allow_view: true, allow_copy: true, allow_export: true,
  nodes: [
    { id: 'synthetic-root', parent_id: null, title: '合成汽车材料分支', sort_key: 0, concept_id: null, snapshot_revision_id: null, reference_unavailable: false },
    { id: 'synthetic-child', parent_id: 'synthetic-root', title: '车身材料', sort_key: 1, concept_id: null, snapshot_revision_id: null, reference_unavailable: true },
  ],
}

function mockView(id: string, scenario: Scenario): SharedSnapshot {
  if (scenario === 'anonymous') throw unavailable(401)
  const authored = readSyntheticGrant(id)
  if (authored) {
    if (scenario !== 'l1') throw unavailable()
    return authored.snapshot
  }
  if (id !== fixture.share_id || scenario === 'expired') throw unavailable()
  if (scenario === 'l3') return { ...fixture, allow_copy: false, allow_export: false }
  return fixture
}

export const sharedSnapshots = {
  read: async (id: string, scenario: Scenario) => validate(isMock ? mockView(id, scenario) : await get<SharedSnapshot>(`/api/v1/personal-tree-shares/${encodeURIComponent(id)}`, scenario), id),
  exportJson: async (id: string, scenario: Scenario) => {
    const view = isMock ? mockView(id, scenario) : await get<SharedSnapshot>(`/api/v1/personal-tree-shares/${encodeURIComponent(id)}/export`, scenario)
    if (!view.allow_export) throw unavailable()
    return validate(view, id)
  },
  copy: async (id: string, scenario: Scenario, key: string): Promise<CopiedTree> => {
    if (isMock) { if (!mockView(id, scenario).allow_copy) throw unavailable(); return { tree_id: 'synthetic-copy-v1', root_node_id: fixture.branch_root_id, version: 1 } }
    const result = await write<CopiedTree>(`/api/v1/personal-tree-shares/${encodeURIComponent(id)}/copy`, 'POST', undefined, key)
    if (!result || typeof result.tree_id !== 'string' || typeof result.root_node_id !== 'string' || !Number.isInteger(result.version)) throw new Error('复制响应与当前接口版本不一致')
    return result
  },
}
