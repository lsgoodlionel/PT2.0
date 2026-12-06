import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { ApiError, api } from '../../api/client'
import { isMock } from '../../api/mode'
import type { CategoryDetail } from '../../api/types'
import { useScenario } from '../account/ScenarioContext'
import { safeReturnTarget } from '../account/returnTarget'
import { createExport, downloadExport, exportError, type ExportFormat, type ExportTicket } from './graphExport'

export function ExportPage() {
  const { scenario } = useScenario()
  const [params] = useSearchParams()
  const root = params.get('root_category_id') ?? ''
  const returnTo = safeReturnTarget(params.get('return_to'))
  const [category, setCategory] = useState<CategoryDetail | null>(null)
  const [scopeError, setScopeError] = useState(false)
  const [format, setFormat] = useState<ExportFormat>('json')
  const [ticket, setTicket] = useState<ExportTicket | null>(null)
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState<'create' | 'download' | ''>('')
  const epoch = useRef(0)
  const uncertain = useRef<{ root: string; format: ExportFormat; key: string } | null>(null)

  useEffect(() => {
    epoch.current++
    uncertain.current = null
    setTicket(null); setCategory(null); setScopeError(false); setNotice('')
    if (isMock || !root) { setScopeError(true); return }
    let active = true
    api.category(root, scenario).then((value) => {
      if (active) { if (value.category_id === root) setCategory(value); else setScopeError(true) }
    }).catch(() => { if (active) setScopeError(true) })
    return () => { active = false }
  }, [root, scenario])

  function changeFormat(next: ExportFormat) {
    if (next === format) return
    epoch.current++
    uncertain.current = null
    setFormat(next); setTicket(null); setNotice('已切换格式，旧导出许可已清空。')
  }
  async function create() {
    if (!category || busy || isMock) return
    const currentEpoch = epoch.current
    const prior = uncertain.current
    const key = prior?.root === category.category_id && prior.format === format ? prior.key : crypto.randomUUID()
    uncertain.current = { root: category.category_id, format, key }
    setTicket(null); setBusy('create'); setNotice('')
    try {
      const value = await createExport(category.category_id, format, key)
      if (epoch.current !== currentEpoch) return
      uncertain.current = null
      setTicket(value)
      setNotice('已生成短时导出许可。下载时服务端会重新核对当前权限。')
    } catch (error) {
      if (epoch.current !== currentEpoch) return
      if (error instanceof ApiError) uncertain.current = null
      setNotice(error instanceof ApiError ? exportError(error, 'create') : '网络中断，服务端可能已受理。同一范围与格式重试会沿用本次幂等键。')
    } finally { setBusy('') }
  }
  async function download() {
    if (!ticket || busy) return
    if (Date.parse(ticket.expires_at) <= Date.now()) { setTicket(null); setNotice('导出许可已到期，请重新生成。'); return }
    const currentEpoch = epoch.current
    const current = ticket
    setBusy('download'); setNotice('')
    try {
      const blob = await downloadExport(current)
      if (epoch.current !== currentEpoch) return
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url; link.download = `PT2-结构导出.${current.format}`; link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
      setTicket(null); setNotice('文件已下载。再次导出需要重新生成许可。')
    } catch (error) {
      if (epoch.current !== currentEpoch) return
      if (!(error instanceof ApiError) && Date.parse(current.expires_at) > Date.now()) setNotice('下载网络中断，未到期的许可可重试；服务端仍会重新核权。')
      else { setTicket(null); setNotice(exportError(error, 'download')) }
    } finally { setBusy('') }
  }
  if (isMock) return <div className="simple-page"><h1>授权导出</h1><p>显式合成模式不提供真实导出，也不生成模拟文件。</p><Link to={returnTo}>返回原页面</Link></div>
  return <div className="simple-page graph-export"><Link className="back" to={returnTo}>← 返回原页面</Link><div className="eyebrow">授权结构导出</div><h1>导出可获准的结构数据</h1><p>浏览权限不等于导出权限。生成与下载分别由服务端核对当前会话、范围及来源许可。</p>
    {scopeError ? <div className="state" role="alert">无法确认此目录，或当前不可访问。请从可见目录重新选择。</div> : !category ? <div className="state" role="status">正在核对可见目录…</div> : <><div className="taxonomy-summary">导出范围：{category.title}。范围来自当前可见目录。</div><fieldset className="export-formats"><legend>文件格式</legend><label><input type="radio" name="export-format" checked={format === 'json'} onChange={() => changeFormat('json')} /> JSON</label><label><input type="radio" name="export-format" checked={format === 'csv'} onChange={() => changeFormat('csv')} /> CSV</label></fieldset><button className="button primary" disabled={!!busy} onClick={() => void create()}>{busy === 'create' ? '正在生成…' : '生成授权导出'}</button>{ticket ? <div className="info-card"><h2>本次许可</h2><p>有效期至 {new Date(ticket.expires_at).toLocaleString('zh-CN')}。以下数量仅为生成时授权结果。</p><p>概念 {ticket.node_count} · 关系 {ticket.edge_count} · 来源 {ticket.source_count}</p><button className="button primary" disabled={!!busy} onClick={() => void download()}>{busy === 'download' ? '正在重新核权…' : `按当前权限下载 ${ticket.format.toUpperCase()}`}</button></div> : <div className="state">尚无可下载文件。拒绝、撤权或到期后需重新生成。</div>}</>}
    {notice && <div className="state" role="alert">{notice}</div>}<p className="export-boundary">此入口只导出获准的世界树结构 JSON／CSV。个人树快照与知识正文导出使用各自独立权限。</p></div>
}
