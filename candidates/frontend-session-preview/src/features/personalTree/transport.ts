import { ApiError, get, write } from '../../api/client'
import { isMock } from '../../api/mode'
import type { Scenario } from '../../api/types'
import { createMockTree, getMockTree, listMockTrees, listMockVersions, restoreMockVersion, saveMockTree } from './mockStore'
import { toServerDocument, type PersonalTree, type TreeNode } from './model'

export type TreeSummary = Pick<PersonalTree, 'tree_id' | 'title' | 'revision'>

interface ServerNode {
  id: string; parent_id: string | null; title: string; note: string; sort_key: number
  concept_id: string | null; canvas_x: number | null; canvas_y: number | null
  concept: { concept_id: string; revision_id: string; title: string } | null
  reference_unavailable: boolean
}
interface ServerTree { schema_version: number; tree_id: string; root_node_id: string; version: number; title: string; nodes: ServerNode[] }
export interface RevisionSummary { version: number; title: string; title_is_exact: boolean; created_at: string; origin_kind: string; restored_from_version: number | null; reason: string | null }
export interface RevisionPage { items: RevisionSummary[]; next_cursor: number | null }
export interface TreeDiffItem { node_id: string; kinds: string[]; before: ServerNode | null; after: ServerNode | null }
export interface TreeDiff { tree_id: string; from_version: number; to_version: number; current_version: number; changes: TreeDiffItem[] }
export const historyContractReady = isMock || import.meta.env.VITE_TREE_HISTORY_R12 === 'enabled'

function fromServer(value: ServerTree): PersonalTree {
  if (value?.schema_version !== 1 || typeof value.tree_id !== 'string' || typeof value.root_node_id !== 'string' || !Number.isInteger(value.version) || !Array.isArray(value.nodes)) throw new Error('个人树服务响应与 v1 合同不一致')
  const nodes: TreeNode[] = value.nodes.map((node) => ({ id: node.id, parent_id: node.parent_id, title: node.title, note: node.note, concept_id: node.concept_id, reference_unavailable: node.reference_unavailable, x: node.canvas_x ?? 0, y: node.canvas_y ?? 0 }))
  return { tree_id: value.tree_id, title: value.title, revision: value.version, root_id: value.root_node_id, nodes }
}

export const personalTrees = {
  list: (scenario: Scenario) => isMock ? listMockTrees(scenario) : get<TreeSummary[]>('/api/v1/personal-trees', scenario),
  create: async (title: string, scenario: Scenario, key: string) => isMock ? createMockTree(title, scenario) : fromServer(await write<ServerTree>('/api/v1/personal-trees', 'POST', { title }, key)),
  get: async (id: string, scenario: Scenario) => isMock ? getMockTree(id, scenario) : fromServer(await get<ServerTree>(`/api/v1/personal-trees/${encodeURIComponent(id)}`, scenario)),
  save: async (draft: PersonalTree, expectedVersion: number, scenario: Scenario, key: string) => isMock ? saveMockTree(draft, expectedVersion, scenario, key) : fromServer(await write<ServerTree>(`/api/v1/personal-trees/${encodeURIComponent(draft.tree_id)}`, 'PUT', toServerDocument(draft, expectedVersion), key)),
  // Real routes are gated until the signed R12 machine contract is integrated.
  versions: async (id: string, scenario: Scenario, cursor?: number): Promise<RevisionPage> => isMock
    ? { items: (await listMockVersions(id, scenario)).map((tree) => ({ version: tree.revision, title: tree.title, title_is_exact: true, created_at: '', origin_kind: 'synthetic', restored_from_version: null, reason: null })), next_cursor: null }
    : historyContractReady ? get<RevisionPage>(`/api/v1/personal-trees/${encodeURIComponent(id)}/revisions?limit=50${cursor ? `&cursor=${cursor}` : ''}`, scenario) : Promise.reject(new Error('版本接口待固定')),
  revision: async (id: string, version: number, scenario: Scenario): Promise<PersonalTree> => isMock
    ? (await listMockVersions(id, scenario)).find((item) => item.revision === version) ?? Promise.reject(new Error('版本不存在'))
    : historyContractReady ? fromServer(await get<ServerTree>(`/api/v1/personal-trees/${encodeURIComponent(id)}/revisions/${version}`, scenario)) : Promise.reject(new Error('版本接口待固定')),
  diff: (id: string, from: number, to: number, scenario: Scenario) => !isMock && historyContractReady
    ? get<TreeDiff>(`/api/v1/personal-trees/${encodeURIComponent(id)}/diff?from_version=${from}&to_version=${to}`, scenario)
    : Promise.reject<TreeDiff>(new Error('差异接口未启用')),
  restore: (id: string, revision: number, expectedVersion: number, reason: string, scenario: Scenario, key: string) => isMock
    ? restoreMockVersion(id, revision, expectedVersion, scenario)
    : historyContractReady ? write<ServerTree>(`/api/v1/personal-trees/${encodeURIComponent(id)}/restore`, 'POST', { expected_version: expectedVersion, source_version: revision, reason }, key).then(fromServer) : Promise.reject<PersonalTree>(new Error('恢复接口待固定')),
}

export function treeErrorMessage(error: unknown): string {
  if (error instanceof ApiError && (error.status === 403 || error.status === 404)) return '这棵树不存在，或当前无法访问'
  if (error instanceof ApiError && error.status === 401) return '登录已失效，请重新登录'
  return error instanceof Error ? error.message : '请求失败，请重试'
}
