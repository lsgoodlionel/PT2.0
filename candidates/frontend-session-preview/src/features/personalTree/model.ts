export interface TreeNode {
  id: string
  parent_id: string | null
  title: string
  note: string
  concept_id: string | null
  reference_unavailable?: boolean
  x: number
  y: number
}

export interface PersonalTree {
  tree_id: string
  title: string
  revision: number
  root_id: string
  nodes: TreeNode[]
}

export function childNodes(tree: PersonalTree, parentId: string): TreeNode[] {
  return tree.nodes.filter((node) => node.parent_id === parentId)
}

export function isDescendant(tree: PersonalTree, nodeId: string, ancestorId: string): boolean {
  let current = tree.nodes.find((node) => node.id === nodeId)
  const visited = new Set<string>()
  while (current?.parent_id) {
    if (visited.has(current.id)) return true
    visited.add(current.id)
    if (current.parent_id === ancestorId) return true
    current = tree.nodes.find((node) => node.id === current?.parent_id)
  }
  return false
}

export function validateTree(tree: PersonalTree): void {
  const ids = new Set(tree.nodes.map((node) => node.id))
  if (ids.size !== tree.nodes.length || !ids.has(tree.root_id)) throw new Error('节点标识重复或根节点缺失')
  for (const node of tree.nodes) {
    if (!node.title.trim()) throw new Error('节点名称不能为空')
    if (node.id === tree.root_id ? node.parent_id !== null : !node.parent_id || !ids.has(node.parent_id)) throw new Error('节点父级无效')
    if (isDescendant(tree, node.id, node.id)) throw new Error('节点不能形成循环')
  }
}

export function toServerDocument(tree: PersonalTree, expectedVersion: number) {
  const slots = new Map<string, number>()
  return { expected_version: expectedVersion, title: tree.title, nodes: tree.nodes.map((node) => {
    const parent = node.parent_id ?? ''
    const sort_key = slots.get(parent) ?? 0
    slots.set(parent, sort_key + 1)
    return {
      id: node.id, parent_id: node.parent_id, title: node.title, note: node.note,
      sort_key, concept_id: node.concept_id, canvas_x: node.x, canvas_y: node.y,
      // Only a server-projected hidden placeholder can preserve a prior link.
      // Never send a hidden target ID or a read-only concept projection.
      reference_unavailable: node.reference_unavailable === true,
    }
  }) }
}
