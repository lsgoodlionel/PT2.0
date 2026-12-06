import type { Category, Concept, Relation, Taxonomy } from '../../api/types'

export const contractVersion = 'pm-w1-v1'
export const seedVersion = 'synthetic-fe-2026-12-04-v2'

export const taxonomies: Taxonomy[] = [
  { kind: 'life', title: '生活应用', root_category_id: 'life-root' },
  { kind: 'discipline', title: '学科目录', root_category_id: 'discipline-root' },
]

export const categories: Category[] = [
  { category_id: 'life-root', code: 'L', title: '生活应用', parent_id: null, sort_key: 0, visible_child_count: 2, capabilities: ['read'] },
  { category_id: 'life-travel', code: 'L.TRAVEL', title: '出行用车', parent_id: 'life-root', sort_key: 1, visible_child_count: 1, capabilities: ['read'] },
  { category_id: 'life-auto', code: 'L.TRAVEL.AUTO', title: '汽车', parent_id: 'life-travel', sort_key: 1, visible_child_count: 0, capabilities: ['read'] },
  { category_id: 'life-work', code: 'L.WORK', title: '工作与职业', parent_id: 'life-root', sort_key: 2, visible_child_count: 0, capabilities: ['read'] },
  { category_id: 'discipline-root', code: 'D', title: '学科目录', parent_id: null, sort_key: 0, visible_child_count: 2, capabilities: ['read'] },
  { category_id: 'discipline-engineering', code: 'D.ENG', title: '工程技术', parent_id: 'discipline-root', sort_key: 1, visible_child_count: 1, capabilities: ['read'] },
  { category_id: 'discipline-auto', code: 'D.ENG.AUTO', title: '交通运输工程', parent_id: 'discipline-engineering', sort_key: 1, visible_child_count: 0, capabilities: ['read'] },
  { category_id: 'discipline-materials', code: 'D.MAT', title: '材料科学', parent_id: 'discipline-root', sort_key: 2, visible_child_count: 0, capabilities: ['read'] },
]

export const categoryConcepts: Record<string, string[]> = {
  'life-auto': ['car'],
  'life-work': ['miner'],
  'discipline-auto': ['car', 'body', 'ecu'],
  'discipline-materials': ['steel', 'steelmaking', 'ore'],
}

const placement = (category_id: string) => {
  const c = categories.find((item) => item.category_id === category_id)!
  return { category_id, category_title: c.title, kind: category_id.startsWith('life') ? 'life' as const : 'discipline' as const }
}

export const concepts: Record<string, Concept> = {
  car: { concept_id: 'car', type_code: 'object', revision_id: 'rev-car-1', title: '汽车', visible_summary: '由车身、动力与电子系统等组成的交通工具。', body_segments: [{ text: '从生活应用和工程学科都可定位到同一个汽车概念。' }], placements: [placement('life-auto'), placement('discipline-auto')], sources: [{ label: '合成演示来源' }], policy_label: '通识', capabilities: ['read', 'reference'] },
  body: { concept_id: 'body', type_code: 'object', revision_id: 'rev-body-1', title: '车身', visible_summary: '承载乘员、部件及外部结构的汽车组成部分。', body_segments: [], placements: [placement('discipline-auto')], sources: [{ label: '合成演示来源' }], policy_label: '通识', capabilities: ['read'] },
  ecu: { concept_id: 'ecu', type_code: 'equipment', revision_id: 'rev-ecu-1', title: '电子控制单元', visible_summary: '车辆电子控制系统中的功能单元。', body_segments: [], placements: [placement('discipline-auto')], sources: [{ label: '合成演示来源' }], policy_label: '通识', capabilities: ['read'] },
  steel: { concept_id: 'steel', type_code: 'material', revision_id: 'rev-steel-1', title: '钢材', visible_summary: '可用于部分车身结构的材料，适用情况随车型而变。', body_segments: [], placements: [placement('discipline-materials')], sources: [{ label: '合成演示来源' }], policy_label: '通识', capabilities: ['read'] },
  steelmaking: { concept_id: 'steelmaking', type_code: 'process', revision_id: 'rev-steelmaking-1', title: '钢铁冶炼', visible_summary: '示例以铁矿石长流程为边界。', body_segments: [], placements: [placement('discipline-materials')], sources: [{ label: '合成演示来源' }], policy_label: '领域进阶', capabilities: ['read'] },
  ore: { concept_id: 'ore', type_code: 'material', revision_id: 'rev-ore-1', title: '铁矿石', visible_summary: '部分钢铁生产路线的原料。', body_segments: [], placements: [placement('discipline-materials')], sources: [{ label: '合成演示来源' }], policy_label: '通识', capabilities: ['read'] },
  mining: { concept_id: 'mining', type_code: 'process', revision_id: 'rev-mining-1', title: '铁矿开采', visible_summary: '取得铁矿石的过程。', body_segments: [], placements: [], sources: [{ label: '合成演示来源' }], policy_label: '领域进阶', capabilities: ['read'] },
  machine: { concept_id: 'machine', type_code: 'equipment', revision_id: 'rev-machine-1', title: '采掘机械', visible_summary: '矿山开采使用的设备。', body_segments: [], placements: [], sources: [{ label: '合成演示来源' }], policy_label: '领域进阶', capabilities: ['read'] },
  miner: { concept_id: 'miner', type_code: 'role', revision_id: 'rev-miner-1', title: '矿山操作人员', visible_summary: '参与采掘设备操作和现场作业的岗位。', body_segments: [], placements: [placement('life-work')], sources: [{ label: '合成演示来源' }], policy_label: '通识', capabilities: ['read'] },
}

type Edge = { id: string; from: string; to: string; type: string; forward: string; reverse: string; scope: string }
export const edges: Edge[] = [
  { id: 'r1', from: 'car', to: 'body', type: 'HAS_COMPONENT', forward: '包含部件', reverse: '是其组成部分', scope: '常见车型' },
  { id: 'r2', from: 'body', to: 'steel', type: 'USES_MATERIAL', forward: '使用材料', reverse: '可用于', scope: '部分车型' },
  { id: 'r3', from: 'steel', to: 'steelmaking', type: 'PRODUCED_BY_PROCESS', forward: '可由工序产出', reverse: '可产出', scope: '铁矿石长流程示例' },
  { id: 'r4', from: 'steelmaking', to: 'ore', type: 'USES_INPUT', forward: '可使用原料', reverse: '可作为原料', scope: '铁矿石长流程' },
  { id: 'r5', from: 'ore', to: 'mining', type: 'OBTAINED_BY_PROCESS', forward: '可由过程取得', reverse: '可取得', scope: '示例路径' },
  { id: 'r6', from: 'mining', to: 'machine', type: 'USES_EQUIPMENT', forward: '使用设备', reverse: '用于', scope: '采掘作业' },
  { id: 'r7', from: 'mining', to: 'miner', type: 'INVOLVES_ROLE', forward: '涉及岗位', reverse: '参与', scope: '作业方式不同' },
  { id: 'r8', from: 'car', to: 'ecu', type: 'HAS_COMPONENT', forward: '包含部件', reverse: '是其组成部分', scope: '电子系统示例' },
]

export function relationView(conceptId: string, visible: (id: string) => boolean): Relation[] {
  return edges.flatMap<Relation>((edge) => {
    if (!visible(edge.from) || !visible(edge.to)) return []
    if (edge.from === conceptId) return [{ relation_id: edge.id, from_concept_id: edge.from, to_concept_id: edge.to, type_code: edge.type, direction: 'out' as const, label: edge.forward, target: { concept_id: edge.to, title: concepts[edge.to].title }, scope: edge.scope, evidence: '合成演示依据' }]
    if (edge.to === conceptId) return [{ relation_id: edge.id, from_concept_id: edge.from, to_concept_id: edge.to, type_code: edge.type, direction: 'in' as const, label: edge.reverse, target: { concept_id: edge.from, title: concepts[edge.from].title }, scope: edge.scope, evidence: '合成演示依据' }]
    return []
  })
}
