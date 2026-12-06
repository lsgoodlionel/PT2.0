import { categories, categoryConcepts, concepts, contractVersion, relationView, seedVersion, taxonomies } from './data'
import conceptTypes from '../../contracts/concept-types-v1.json'
import relationTypes from '../../contracts/relation-types-v1.json'
import type { Category, Concept, Direction, Me, Page, Scenario, Taxonomy } from '../../api/types'

export { contractVersion, seedVersion }

function apiError(status: number, code: string, message: string, details: Record<string, unknown> = {}) {
  return new Response(JSON.stringify({ error: { code, message, request_id: 'synthetic-request', details, retryable: false } }), { status, headers: { 'Content-Type': 'application/json' } })
}

function ok(data: unknown) { return new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } }) }

function canRead(id: string, scenario: Scenario) {
  if (scenario === 'anonymous') return false
  return !['steelmaking', 'mining', 'machine'].includes(id) || scenario === 'l3'
}

function list<T>(items: T[]): Page<T> { return { items, next_cursor: null } }

function relationPage<T>(items: T[], limitText: string | null, cursorText: string | null): Page<T> | null {
  const limit = limitText === null ? 50 : Number(limitText)
  const start = cursorText === null ? 0 : Number(cursorText)
  if (!Number.isInteger(limit) || limit < 1 || limit > 100 || !Number.isInteger(start) || start < 0 || (cursorText !== null && String(start) !== cursorText)) return null
  const end = Math.min(items.length, start + limit)
  return { items: items.slice(start, end), next_cursor: end < items.length ? String(end) : null }
}

function insideBranch(categoryId: string, branchId: string): boolean {
  let current = categories.find((item) => item.category_id === categoryId)
  while (current) {
    if (current.category_id === branchId) return true
    current = categories.find((item) => item.category_id === current?.parent_id)
  }
  return false
}

export async function mockGet(path: string, scenario: Scenario): Promise<Response> {
  await new Promise((resolve) => setTimeout(resolve, 110))
  const url = new URL(path, window.location.origin)
  if (!url.pathname.startsWith('/api/v1/')) return apiError(404, 'RESOURCE_NOT_FOUND', '资源不存在')
  if (url.pathname === '/api/v1/me') {
    if (scenario === 'anonymous') return apiError(401, 'AUTH_REQUIRED', '请先登录')
    const data: Me = { account: { id: `synthetic-${scenario}`, status: 'active', read_level: scenario === 'l3' ? 'L3' : 'L1', domain_qualifications: scenario === 'l3' ? ['materials', 'mining'] : [], capabilities: ['world.read'], auth_epoch: scenario === 'expired' ? 2 : 1 } }
    return ok(data)
  }
  if (scenario === 'anonymous') return apiError(401, 'AUTH_REQUIRED', '请先登录')
  if (url.pathname === '/api/v1/taxonomies') return ok(list<Taxonomy>(taxonomies))
  const detailMatch = url.pathname.match(/^\/api\/v1\/categories\/([^/]+)$/)
  if (detailMatch) {
    const category = categories.find((item) => item.category_id === detailMatch[1])
    if (!category) return apiError(404, 'RESOURCE_NOT_FOUND', '资源不存在')
    const ancestors: { id: string; title: string }[] = []
    let parentId = category.parent_id
    while (parentId) {
      const parent = categories.find((item) => item.category_id === parentId)
      if (!parent) break
      if (parent.parent_id) ancestors.unshift({ id: parent.category_id, title: parent.title })
      parentId = parent.parent_id
    }
    return ok({ ...category, ancestors })
  }
  const categoryMatch = url.pathname.match(/^\/api\/v1\/categories\/([^/]+)\/children$/)
  if (categoryMatch) {
    const parent = categoryMatch[1]
    if (!categories.some((category) => category.category_id === parent)) return apiError(404, 'RESOURCE_NOT_FOUND', '资源不存在')
    return ok(list<Category>(categories.filter((category) => category.parent_id === parent)))
  }
  const categoryConceptMatch = url.pathname.match(/^\/api\/v1\/categories\/([^/]+)\/concepts$/)
  if (categoryConceptMatch) {
    const id = categoryConceptMatch[1]
    if (!categories.some((category) => category.category_id === id)) return apiError(404, 'RESOURCE_NOT_FOUND', '资源不存在')
    return ok(list<Concept>((categoryConcepts[id] ?? []).filter((conceptId) => canRead(conceptId, scenario)).map((conceptId) => concepts[conceptId])))
  }
  const relationMatch = url.pathname.match(/^\/api\/v1\/concepts\/([^/]+)\/relations$/)
  if (relationMatch) {
    const id = relationMatch[1]
    if (!concepts[id]) return apiError(404, 'RESOURCE_NOT_FOUND', '资源不存在')
    if (!canRead(id, scenario)) return apiError(id === 'steelmaking' ? 403 : 404, id === 'steelmaking' ? 'ACCESS_DENIED' : 'RESOURCE_NOT_FOUND', id === 'steelmaking' ? '当前资格无法查看' : '资源不存在', id === 'steelmaking' ? { discoverable: true, application_hint: '可申请材料领域资质' } : {})
    const direction = (url.searchParams.get('direction') ?? 'both') as Direction
    const type = url.searchParams.get('type')
    if (!['both', 'out', 'in'].includes(direction)) return apiError(422, 'VALIDATION_FAILED', '关系方向无效')
    const visible = relationView(id, (candidate) => canRead(candidate, scenario)).filter((relation) => (direction === 'both' || relation.direction === direction) && (!type || relation.type_code === type))
    const page = relationPage(visible, url.searchParams.get('limit'), url.searchParams.get('cursor'))
    return page ? ok(page) : apiError(422, 'VALIDATION_FAILED', '关系分页条件无效')
  }
  const conceptMatch = url.pathname.match(/^\/api\/v1\/concepts\/([^/]+)$/)
  if (conceptMatch) {
    const id = conceptMatch[1]
    if (!concepts[id]) return apiError(404, 'RESOURCE_NOT_FOUND', '资源不存在')
    if (!canRead(id, scenario)) return apiError(id === 'steelmaking' ? 403 : 404, id === 'steelmaking' ? 'ACCESS_DENIED' : 'RESOURCE_NOT_FOUND', id === 'steelmaking' ? '当前资格无法查看' : '资源不存在', id === 'steelmaking' ? { discoverable: true, application_hint: '可申请材料领域资质' } : {})
    return ok(concepts[id])
  }
  if (url.pathname === '/api/v1/search') {
    const q = (url.searchParams.get('q') ?? '').trim().toLocaleLowerCase()
    const kind = url.searchParams.get('kind')
    const branch = url.searchParams.get('branch_id')
    const type = url.searchParams.get('type')
    const relationType = url.searchParams.get('relation_type')
    if (kind && !['life', 'discipline'].includes(kind)) return apiError(422, 'VALIDATION_FAILED', '目录视角无效')
    if (type && !conceptTypes.types.some((item) => item.code === type)) return apiError(422, 'VALIDATION_FAILED', '知识类型无效')
    if (relationType && !relationTypes.types.some((item) => item.code === relationType)) return apiError(422, 'VALIDATION_FAILED', '关系类型无效')
    if (branch && !categories.some((category) => category.category_id === branch)) return apiError(404, 'RESOURCE_NOT_FOUND', '资源不存在')
    const items = Object.values(concepts).filter((concept) => canRead(concept.concept_id, scenario) && (!type || concept.type_code === type) && (!relationType || relationView(concept.concept_id, (id) => canRead(id, scenario)).some((relation) => relation.type_code === relationType)) && (!q || `${concept.title} ${concept.body_segments.map((segment) => segment.text).join(' ')}`.toLocaleLowerCase().includes(q)) && (!kind || concept.placements.some((placement) => placement.kind === kind)) && (!branch || concept.placements.some((placement) => insideBranch(placement.category_id, branch))))
    return ok(list(items.map((concept) => ({ ...concept, matched_paths: concept.placements.filter((placement) => (!kind || placement.kind === kind) && (!branch || insideBranch(placement.category_id, branch))).map((placement) => placement.category_title) }))))
  }
  return apiError(404, 'RESOURCE_NOT_FOUND', '资源不存在')
}
