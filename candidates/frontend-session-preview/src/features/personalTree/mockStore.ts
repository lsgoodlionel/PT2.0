import { ApiError, api } from '../../api/client'
import type { Scenario } from '../../api/types'
import { validateTree, type PersonalTree } from './model'

// This store is deliberately available only in the explicit mock build.
const namespace = 'pt2:w2:synthetic-personal-trees:v1:'
const key = (scenario: Scenario) => `${namespace}${scenario}`
const historyKey = (scenario: Scenario, treeId: string) => `${namespace}history:${scenario}:${treeId}`
function history(scenario: Scenario, treeId: string): PersonalTree[] {
  try { return JSON.parse(localStorage.getItem(historyKey(scenario, treeId)) ?? '[]') as PersonalTree[] } catch { return [] }
}
function archive(scenario: Scenario, tree: PersonalTree) {
  const versions = history(scenario, tree.tree_id).filter((item) => item.revision !== tree.revision)
  localStorage.setItem(historyKey(scenario, tree.tree_id), JSON.stringify([...versions, tree]))
}

function read(scenario: Scenario): PersonalTree[] {
  try { return JSON.parse(localStorage.getItem(key(scenario)) ?? '[]') as PersonalTree[] } catch { return [] }
}
function write(scenario: Scenario, trees: PersonalTree[]) { localStorage.setItem(key(scenario), JSON.stringify(trees)) }
function inaccessible(): never { throw new ApiError(401, { error: { code: 'AUTH_REQUIRED', message: '请先登录', request_id: '', details: {}, retryable: false } }) }
function missing(): never { throw new ApiError(404, { error: { code: 'RESOURCE_NOT_FOUND', message: '资源不存在，或当前不可访问', request_id: '', details: {}, retryable: false } }) }
const copy = <T,>(value: T): T => structuredClone(value)

export async function listMockTrees(scenario: Scenario): Promise<PersonalTree[]> {
  if (scenario === 'anonymous') inaccessible()
  return copy(read(scenario))
}
export async function getMockTree(id: string, scenario: Scenario): Promise<PersonalTree> {
  if (scenario === 'anonymous') inaccessible()
  const tree = read(scenario).find((item) => item.tree_id === id)
  return tree ? copy(tree) : missing()
}
export async function createMockTree(title: string, scenario: Scenario): Promise<PersonalTree> {
  if (scenario === 'anonymous') inaccessible()
  const treeId = crypto.randomUUID()
  const rootId = crypto.randomUUID()
  const tree: PersonalTree = { tree_id: treeId, title: title.trim(), revision: 1, root_id: rootId, nodes: [{ id: rootId, parent_id: null, title: title.trim(), note: '', concept_id: null, x: 0, y: 0 }] }
  validateTree(tree)
  write(scenario, [...read(scenario), tree])
  archive(scenario, tree)
  return copy(tree)
}
export async function saveMockTree(draft: PersonalTree, expectedRevision: number, scenario: Scenario, _idempotencyKey: string): Promise<PersonalTree> {
  if (scenario === 'anonymous') inaccessible()
  validateTree(draft)
  const trees = read(scenario)
  const index = trees.findIndex((item) => item.tree_id === draft.tree_id)
  if (index < 0) missing()
  if (trees[index].revision !== expectedRevision) throw new ApiError(409, { error: { code: 'REVISION_CONFLICT', message: '服务端已有较新的修订；本地改动仍保留，请核对后重试', request_id: '', details: { current_revision: trees[index].revision }, retryable: false } })
  // A public concept is looked up again at save time; a private link never
  // grants access to its body or writes back to the public graph.
  for (const node of draft.nodes) if (node.concept_id) {
    const concept = await api.concept(node.concept_id, scenario)
    if (!concept.capabilities.includes('reference')) missing()
  }
  const saved = copy({ ...draft, revision: expectedRevision + 1 })
  trees[index] = saved
  write(scenario, trees)
  archive(scenario, saved)
  return copy(saved)
}

export async function listMockVersions(id: string, scenario: Scenario): Promise<PersonalTree[]> {
  await getMockTree(id, scenario)
  return copy(history(scenario, id).sort((a, b) => b.revision - a.revision))
}

export async function restoreMockVersion(id: string, sourceRevision: number, expectedRevision: number, scenario: Scenario): Promise<PersonalTree> {
  const current = await getMockTree(id, scenario)
  if (current.revision !== expectedRevision) throw new ApiError(409, { error: { code: 'REVISION_CONFLICT', message: '树已有较新修订', request_id: '', details: {}, retryable: false } })
  const source = history(scenario, id).find((item) => item.revision === sourceRevision)
  if (!source) missing()
  const restored = copy({ ...source, revision: current.revision + 1 })
  const trees = read(scenario)
  write(scenario, trees.map((item) => item.tree_id === id ? restored : item))
  archive(scenario, restored)
  return copy(restored)
}
