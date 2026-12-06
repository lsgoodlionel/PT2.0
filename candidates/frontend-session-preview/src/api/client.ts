import { mockGet } from '../mocks/v1/transport'
import { isMock } from './mode'
import type { ApiErrorBody, Category, CategoryDetail, Concept, Direction, Me, PackageDecisionInput, PackageOps, PackagePreview, Page, Relation, Scenario, Taxonomy } from './types'

export class ApiError extends Error {
  constructor(public status: number, public body: ApiErrorBody) { super(body.error.message) }
  get code() { return this.body.error.code }
  get details() { return this.body.error.details }
}

function contractError(): ApiError {
  return new ApiError(502, { error: { code: 'CONTRACT_MISMATCH', message: '服务响应与当前接口版本不一致', request_id: '', details: {}, retryable: false } })
}

function apiErrorBody(value: unknown): ApiErrorBody {
  if (value && typeof value === 'object' && 'error' in value) {
    const error = (value as { error?: Record<string, unknown> }).error
    if (error && typeof error.code === 'string' && typeof error.message === 'string') return { error: { code: error.code, message: error.message, request_id: typeof error.request_id === 'string' ? error.request_id : '', details: error.details && typeof error.details === 'object' ? error.details as Record<string, unknown> : {}, retryable: error.retryable === true } }
  }
  return { error: { code: 'INVALID_RESPONSE', message: '服务返回了无法读取的错误', request_id: '', details: {}, retryable: false } }
}

function requirePage<T>(value: Page<T>): Page<T> {
  if (!value || !Array.isArray(value.items) || !('next_cursor' in value)) throw contractError()
  return value
}

function requireMe(value: Me): Me {
  const account = value?.account
  if (!account || typeof account.id !== 'string' || typeof account.status !== 'string' || typeof account.auth_epoch !== 'number' || !Array.isArray(account.capabilities) || !Array.isArray(account.domain_qualifications)) throw contractError()
  return value
}

function requireConcept(value: Concept): Concept {
  if (!value || typeof value.concept_id !== 'string' || typeof value.title !== 'string' || typeof value.type_code !== 'string' || typeof value.visible_summary !== 'string' || !Array.isArray(value.body_segments) || !Array.isArray(value.placements) || !Array.isArray(value.sources) || !Array.isArray(value.capabilities)) throw contractError()
  return value
}

function requirePackage(value: PackageOps): PackageOps {
  if (!value || typeof value.package_id !== 'string' || !/^[0-9a-f]{64}$/.test(value.digest_sha256) || typeof value.state !== 'string' || !Array.isArray(value.domains) || !Array.isArray(value.decisions) || typeof value.publications !== 'number') throw contractError()
  return value
}

function requirePackagePreview(value: PackagePreview): PackagePreview {
  if (!value || typeof value.package_id !== 'string' || !/^[0-9a-f]{64}$/.test(value.digest_sha256) || typeof value.can_compare !== 'boolean' || typeof value.lineage_verified !== 'boolean' || !['string', 'object'].includes(typeof value.base_package_id) || !['string', 'object'].includes(typeof value.base_digest_sha256) || (value.base_package_id !== null && typeof value.base_package_id !== 'string') || (value.base_digest_sha256 !== null && (typeof value.base_digest_sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(value.base_digest_sha256))) || !value.changes || typeof value.changes !== 'object' || !Array.isArray(value.version_conflicts) || !Array.isArray(value.data_gaps) || !Array.isArray(value.source_license_assessments) || typeof value.publishable !== 'boolean') throw contractError()
  for (const changes of Object.values(value.changes)) {
    if (!changes || !['added', 'updated', 'archived', 'unchanged'].every((key) => Array.isArray(changes[key as keyof typeof changes]))) throw contractError()
  }
  for (const assessment of value.source_license_assessments) {
    if (!assessment || typeof assessment.source_code !== 'string' || !['unresolved', 'declared_unverified'].includes(assessment.status) || !Array.isArray(assessment.reason_codes) || !assessment.reason_codes.every((code) => typeof code === 'string') || typeof assessment.use_scope_declared !== 'boolean') throw contractError()
  }
  return value
}

export async function get<T>(path: string, scenario: Scenario): Promise<T> {
  const response = isMock ? await mockGet(path, scenario) : await fetch(path, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
  const json = await response.json().catch(() => {
    throw new ApiError(response.status || 502, { error: { code: 'INVALID_RESPONSE', message: '服务返回了无法读取的响应', request_id: '', details: {}, retryable: true } })
  })
  if (!response.ok) throw new ApiError(response.status, apiErrorBody(json))
  return json as T
}

function csrfToken(): string | undefined {
  const meta = document.querySelector<HTMLMetaElement>('meta[name="csrf-token"]')?.content
  if (meta) return meta
  const entry = document.cookie.split('; ').find((part) => part.startsWith('pt_csrf='))
  return entry ? decodeURIComponent(entry.slice('pt_csrf='.length)) : undefined
}

export async function write<T>(path: string, method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', payload?: unknown, idempotencyKey?: string): Promise<T> {
  if (isMock) throw new ApiError(501, { error: { code: 'MOCK_WRITE_UNAVAILABLE', message: '此演示不执行写入', request_id: '', details: {}, retryable: false } })
  const csrf = csrfToken()
  if (!csrf) throw new ApiError(403, { error: { code: 'CSRF_UNAVAILABLE', message: '会话校验信息不可用，请重新登录', request_id: '', details: {}, retryable: false } })
  const response = await fetch(path, { method, credentials: 'same-origin', headers: { Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRF-Token': csrf, ...(idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : {}) }, body: payload === undefined ? undefined : JSON.stringify(payload) })
  const json = await response.json().catch(() => { throw new ApiError(response.status || 502, { error: { code: 'INVALID_RESPONSE', message: '服务返回了无法读取的响应', request_id: '', details: {}, retryable: true } }) })
  if (!response.ok) throw new ApiError(response.status, apiErrorBody(json))
  return json as T
}

export async function login(email: string, password: string): Promise<Me> {
  if (isMock) throw contractError()
  let response: Response
  try {
    response = await fetch('/api/v1/auth/login', { method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json', 'Content-Type': 'application/json' }, body: JSON.stringify({ email, password }) })
  } catch { throw new ApiError(0, { error: { code: 'NETWORK_ERROR', message: '暂时无法连接登录服务', request_id: '', details: {}, retryable: true } }) }
  const json = await response.json().catch(() => { throw contractError() })
  if (!response.ok) throw new ApiError(response.status, apiErrorBody(json))
  return requireMe(json as Me)
}

export async function logout(): Promise<void> {
  const result = await write<{ logged_out: boolean }>('/api/v1/auth/logout', 'POST')
  if (result.logged_out !== true) throw contractError()
}

const q = (value: string) => encodeURIComponent(value)
export const api = {
  me: (scenario: Scenario) => get<Me>('/api/v1/me', scenario).then(requireMe),
  taxonomies: (scenario: Scenario) => get<Page<Taxonomy>>('/api/v1/taxonomies', scenario).then(requirePage),
  children: (categoryId: string, scenario: Scenario, cursor?: string) => get<Page<Category>>(`/api/v1/categories/${q(categoryId)}/children${cursor ? `?cursor=${q(cursor)}` : ''}`, scenario).then(requirePage),
  category: (categoryId: string, scenario: Scenario) => get<CategoryDetail>(`/api/v1/categories/${q(categoryId)}`, scenario),
  categoryConcepts: (categoryId: string, scenario: Scenario, cursor?: string) => get<Page<Concept>>(`/api/v1/categories/${q(categoryId)}/concepts${cursor ? `?cursor=${q(cursor)}` : ''}`, scenario).then(requirePage),
  concept: (conceptId: string, scenario: Scenario) => get<Concept>(`/api/v1/concepts/${q(conceptId)}`, scenario).then(requireConcept),
  relations: (conceptId: string, direction: Direction, scenario: Scenario, cursor?: string) => {
    const params = new URLSearchParams({ direction, limit: isMock ? '1' : '20' })
    if (cursor) params.set('cursor', cursor)
    return get<Page<Relation>>(`/api/v1/concepts/${q(conceptId)}/relations?${params}`, scenario).then(requirePage)
  },
  search: (params: URLSearchParams, scenario: Scenario) => {
    const supported = new URLSearchParams()
    for (const key of ['q', 'kind', 'branch_id', 'type', 'relation_type', 'cursor', 'limit']) { const value = params.get(key); if (value) supported.set(key, value) }
    return get<Page<Concept & { matched_paths: string[] }>>(`/api/v1/search?${supported}`, scenario).then(requirePage)
  },
  opsPackages: (scenario: Scenario) => get<Page<PackageOps>>('/api/v1/ops/kb/packages', scenario).then(requirePage),
  opsPackage: (packageId: string, scenario: Scenario) => get<PackageOps>(`/api/v1/ops/kb/packages/${q(packageId)}`, scenario).then(requirePackage),
  opsPackagePreview: (packageId: string, scenario: Scenario) => get<PackagePreview>(`/api/v1/ops/kb/packages/${q(packageId)}/preview`, scenario).then(requirePackagePreview),
  beginPackageReview: (packageId: string, digest: string) => write<PackageOps>(`/api/v1/ops/kb/packages/${q(packageId)}/begin-review`, 'POST', { expected_digest: digest }).then(requirePackage),
  professionalPackageDecision: (packageId: string, domainCode: string, input: PackageDecisionInput) => write<PackageOps>(`/api/v1/ops/kb/packages/${q(packageId)}/professional-decisions`, 'POST', { ...input, domain_code: domainCode }).then(requirePackage),
  adminPackageDecision: (packageId: string, input: PackageDecisionInput) => write<PackageOps>(`/api/v1/ops/kb/packages/${q(packageId)}/admin-decision`, 'POST', input).then(requirePackage),
}
