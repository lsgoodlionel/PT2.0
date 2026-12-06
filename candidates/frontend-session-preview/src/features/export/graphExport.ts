import { ApiError, write } from '../../api/client'

export type ExportFormat = 'json' | 'csv'
export interface ExportTicket {
  export_id: string
  schema_version: 1
  format: ExportFormat
  root_category_id: string
  expires_at: string
  download_path: string
  node_count: number
  edge_count: number
  source_count: number
}

export const downloadPath = (id: string) => `/api/v1/exports/${encodeURIComponent(id)}/download`

export function validTicket(value: ExportTicket, root: string, format: ExportFormat): boolean {
  return value?.schema_version === 1 && value.root_category_id === root && value.format === format &&
    typeof value.export_id === 'string' && value.export_id.length > 0 &&
    value.download_path === downloadPath(value.export_id) && Number.isFinite(Date.parse(value.expires_at)) &&
    ['node_count', 'edge_count', 'source_count'].every((key) => Number.isSafeInteger(value[key as keyof ExportTicket]) && Number(value[key as keyof ExportTicket]) >= 0)
}

export async function createExport(root: string, format: ExportFormat, key: string): Promise<ExportTicket> {
  const ticket = await write<ExportTicket>('/api/v1/exports', 'POST', { schema_version: 1, root_category_id: root, format }, key)
  if (!validTicket(ticket, root, format)) throw new Error('服务返回了无效的导出许可')
  return ticket
}

export async function downloadExport(ticket: ExportTicket): Promise<Blob> {
  const response = await fetch(downloadPath(ticket.export_id), { credentials: 'same-origin', headers: { Accept: ticket.format === 'json' ? 'application/json' : 'text/csv' } })
  if (!response.ok) throw new ApiError(response.status, { error: { code: 'EXPORT_DOWNLOAD_FAILED', message: '当前无法下载', request_id: '', details: {}, retryable: response.status >= 500 } })
  if (response.headers.get('content-type')?.split(';', 1)[0]?.trim() !== (ticket.format === 'json' ? 'application/json' : 'text/csv')) throw new Error('下载文件类型与所选格式不符')
  return response.blob()
}

export function exportError(error: unknown, phase: 'create' | 'download'): string {
  const status = error instanceof ApiError ? error.status : 0
  if (status === 401) return '会话已失效。重新登录后再核对导出范围。'
  if (status === 403) return '当前范围没有获准导出的内容。可缩小范围或核对资格。'
  if (status === 404) return '导出请求已失效，或当前不可访问。请重新生成。'
  if (status === 409) return '导出内容或请求已变化，请重新核对范围并生成。'
  if (status === 413) return '当前范围超过导出上限，请缩小范围。'
  if (status === 422) return '范围或格式无效，请检查后重试。'
  return phase === 'create' ? '导出服务暂时不可用，请稍后重试。' : '下载暂时不可用，请稍后重试。'
}
