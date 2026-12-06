import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { ApiError, get } from '../../api/client'
import { isMock } from '../../api/mode'
import { loginTarget } from '../account/returnTarget'
import { useScenario } from '../account/ScenarioContext'
import { sharedSnapshots, type SharedNode, type SharedSnapshot } from './transport'
import { localTimeLabel } from './timeLabel'

function message(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return '请先登录，再核对这份分享的访问资格。'
    if (error.status === 403 || error.status === 404) return '这份分享不存在，或当前无法访问。'
    if (error.status === 409) return '这份分享的状态已更新，请重新读取后再试。'
    if (error.status === 0 || error.status >= 500) return '暂时无法连接服务，请稍后重试。'
  }
  return '操作未完成，请重试。'
}

function Outline({ nodes, shareId }: { nodes: SharedNode[]; shareId: string }) {
  const byParent = new Map<string | null, SharedNode[]>()
  nodes.forEach((node) => byParent.set(node.parent_id, [...(byParent.get(node.parent_id) ?? []), node]))
  function list(parent: string | null, depth: number): React.ReactNode {
    if (depth > nodes.length) return null
    return <ul className="share-outline">{(byParent.get(parent) ?? []).sort((a, b) => a.sort_key - b.sort_key).map((node) =>
      <li key={node.id}><div className="share-node"><strong>{node.title}</strong>{node.reference_unavailable ? <small>关联的公共知识当前不可查看</small> : node.concept_id && node.snapshot_revision_id ? <small>公共知识引用 · 固定修订 {node.snapshot_revision_id} · <Link to={`/app/concepts/${encodeURIComponent(node.concept_id)}?from=${encodeURIComponent(`/app/shared/${encodeURIComponent(shareId)}`)}`}>按当前权限打开概念</Link></small> : null}</div>{list(node.id, depth + 1)}</li>
    )}</ul>
  }
  return list(null, 0)
}

export function SharedSnapshotPage() {
  const { shareId = '' } = useParams()
  const { scenario } = useScenario()
  const [snapshot, setSnapshot] = useState<SharedSnapshot | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [unauthenticated, setUnauthenticated] = useState(false)
  const [activity, setActivity] = useState('')
  const [busy, setBusy] = useState(false)
  const [copiedTreeId, setCopiedTreeId] = useState('')
  const [copyOrigin, setCopyOrigin] = useState('')
  const copyKey = useRef<string | null>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const request = useRef(0)

  async function reload() {
    const current = ++request.current
    setSnapshot(null); setCopiedTreeId(''); setCopyOrigin(''); setError(''); setActivity(''); setLoading(true)
    try {
      const next = await sharedSnapshots.read(shareId, scenario)
      if (current === request.current) { setSnapshot(next); setUnauthenticated(false); setLoading(false) }
    } catch (failure) {
      if (current === request.current) { setSnapshot(null); setError(message(failure)); setUnauthenticated(failure instanceof ApiError && failure.status === 401); setLoading(false) }
    }
  }
  useEffect(() => { void reload(); return () => { request.current += 1 } }, [shareId, scenario])
  useEffect(() => { if (!loading) heading.current?.focus() }, [loading, error, snapshot])

  async function download() {
    if (!snapshot || busy || !snapshot.allow_export) return
    setBusy(true); setActivity('正在重新核对下载权限…')
    try {
      const authorized = await sharedSnapshots.exportJson(shareId, scenario)
      const file = new Blob([JSON.stringify(authorized, null, 2)], { type: 'application/json;charset=utf-8' })
      const url = URL.createObjectURL(file)
      const link = document.createElement('a'); link.href = url; link.download = `personal-tree-share-${encodeURIComponent(shareId)}.json`; link.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
      setActivity('已下载当前获授权的 JSON 快照。')
    } catch (failure) {
      setActivity(message(failure))
      if (failure instanceof ApiError && (failure.status === 401 || failure.status === 403 || failure.status === 404)) void reload()
    } finally { setBusy(false) }
  }

  async function copy() {
    if (!snapshot || busy || !snapshot.allow_copy) return
    const key = copyKey.current ?? crypto.randomUUID(); copyKey.current = key
    setBusy(true); setActivity('正在重新核对复制权限…')
    try {
      const result = await sharedSnapshots.copy(shareId, scenario, key)
      copyKey.current = null; setCopiedTreeId(result.tree_id)
      setActivity(isMock ? '已生成合成副本示意；没有写入服务端。' : '已复制到你的知识库，可打开独立副本。')
      if (!isMock && import.meta.env.VITE_SHARE_TERM_R12 === 'enabled') {
        try {
          const origin = await get<{ origin_kind: string; copied_at: string }>(`/api/v1/personal-trees/${encodeURIComponent(result.tree_id)}/copy-origin`, scenario)
          if (origin.origin_kind === 'shared_snapshot') setCopyOrigin(`此树是共享快照的独立副本；复制时间：${localTimeLabel(origin.copied_at)}。出处记录不提供原作者私树访问权。`)
        } catch { setCopyOrigin('副本已建立；出处说明暂不可读取。') }
      }
    } catch (failure) {
      setActivity(message(failure))
      if (failure instanceof ApiError && (failure.status === 401 || failure.status === 403 || failure.status === 404)) { copyKey.current = null; void reload() }
    } finally { setBusy(false) }
  }

  return <div className="simple-page share-page"><Link className="back" to="/app/my-trees">← 我的知识库</Link>
    <div className="eyebrow">共享快照 / {isMock ? '合成演示' : '读者视图'}</div>
    <h1 ref={heading} tabIndex={-1}>共享的个人树分支</h1>
    {loading ? <p role="status">正在核对当前访问资格和分享内容…</p> : error ? <div className="state" role="alert"><p>{error}</p>{unauthenticated ? <Link className="button primary" to={loginTarget(`/app/shared/${encodeURIComponent(shareId)}`)}>前往登录</Link> : <button className="button" onClick={() => void reload()}>重新核对</button>}</div> : snapshot && <>
      <p>这是固定树修订 {snapshot.tree_version} 的授权快照。作者后续草稿不会自动进入此页；公共引用每次按当前权限核对。</p>
      <div className="share-permissions" aria-label="当前分享许可"><span>查看：已允许</span><span>下载：{snapshot.allow_export ? '已允许' : '未获许可'}</span><span>复制：{snapshot.allow_copy ? '已允许' : '未获许可'}</span></div>
      <p>{snapshot.expires_at === undefined ? '服务端尚未提供分享期限。请以当前访问资格为准。' : snapshot.expires_at === null ? '此分享没有设置自动到期；作者仍可撤回。' : `分享有效至 ${localTimeLabel(snapshot.expires_at)}；到期后需重新核对访问。`}</p>
      <div className="share-actions"><button className="button" onClick={() => void reload()} disabled={busy}>重新核对</button><button className="button primary" onClick={() => void download()} disabled={busy || !snapshot.allow_export}>下载 JSON</button><button className="button" onClick={() => void copy()} disabled={busy || !snapshot.allow_copy || !!copiedTreeId}>复制到我的知识库</button></div>
      {activity && <p className="share-activity" role="status">{activity}</p>}
      {copiedTreeId && !isMock && <Link className="button" to={`/app/my-trees/${encodeURIComponent(copiedTreeId)}`}>打开我的副本</Link>}
      {copyOrigin && <p className="export-boundary" role="status">{copyOrigin}</p>}
      <section aria-label="共享大纲"><h2>共享分支</h2><Outline nodes={snapshot.nodes} shareId={shareId} /></section>
      <p className="export-boundary">页面只呈现本次授权的共享投影。下载在请求时重新校验许可；已保存在设备上的文件无法远程收回。</p>
    </>}
  </div>
}
