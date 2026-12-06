import type { PersonalTree } from '../personalTree/model'
import type { SharedSnapshot } from './transport'

export interface SyntheticGrant {
  share_id: string
  tree_id: string
  recipient_label: string
  snapshot: SharedSnapshot
  revoked: boolean
}

const key = 'pt2-r11-synthetic-author-shares'

export function syntheticGrants(): SyntheticGrant[] {
  try { return JSON.parse(sessionStorage.getItem(key) ?? '[]') as SyntheticGrant[] } catch { return [] }
}
function save(items: SyntheticGrant[]) { sessionStorage.setItem(key, JSON.stringify(items)) }

export function syntheticProjection(tree: PersonalTree, branchId: string, allowCopy: boolean, allowExport: boolean, shareId: string): SharedSnapshot {
  const selected = new Set([branchId])
  for (let i = 0; i < tree.nodes.length; i++) {
    for (const node of tree.nodes) if (node.parent_id && selected.has(node.parent_id)) selected.add(node.id)
  }
  const branch = tree.nodes.filter((node) => selected.has(node.id))
  if (!branch.some((node) => node.id === branchId)) throw new Error('选中分支不存在')
  return {
    schema_version: 1, share_id: shareId, tree_version: tree.revision, branch_root_id: branchId,
    allow_view: true, allow_copy: allowCopy, allow_export: allowExport,
    nodes: branch.map((node, index) => ({
      id: node.id, parent_id: node.id === branchId ? null : node.parent_id,
      title: node.title, sort_key: index,
      concept_id: null, snapshot_revision_id: null,
      reference_unavailable: Boolean(node.concept_id || node.reference_unavailable),
    })),
  }
}

export function addSyntheticGrant(tree: PersonalTree, branchId: string, allowCopy: boolean, allowExport: boolean): SyntheticGrant {
  const shareId = `synthetic-author-${crypto.randomUUID()}`
  const grant: SyntheticGrant = { share_id: shareId, tree_id: tree.tree_id, recipient_label: '合成读者 B', snapshot: syntheticProjection(tree, branchId, allowCopy, allowExport, shareId), revoked: false }
  save([grant, ...syntheticGrants()]); return grant
}
export function revokeSyntheticGrant(shareId: string) { save(syntheticGrants().map((item) => item.share_id === shareId ? { ...item, revoked: true } : item)) }
export function readSyntheticGrant(shareId: string): SyntheticGrant | undefined { return syntheticGrants().find((item) => item.share_id === shareId && !item.revoked) }
