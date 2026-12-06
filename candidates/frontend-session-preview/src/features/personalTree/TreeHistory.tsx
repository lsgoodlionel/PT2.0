import { useEffect, useRef, useState } from 'react'
import { ApiError } from '../../api/client'
import { isMock } from '../../api/mode'
import type { Scenario } from '../../api/types'
import type { PersonalTree, TreeNode } from './model'
import { historyContractReady, personalTrees, type RevisionSummary, type TreeDiff } from './transport'

function describe(node: TreeNode): string {
  return `${node.title}（${node.parent_id === null ? '根节点' : '子节点'}）`
}

function changes(current: PersonalTree, older: PersonalTree): string[] {
  const before = new Map(older.nodes.map((node) => [node.id, node]))
  const after = new Map(current.nodes.map((node) => [node.id, node]))
  const result: string[] = []
  if (older.title !== current.title) result.push(`树名：${older.title} → ${current.title}`)
  for (const node of older.nodes) if (!after.has(node.id)) result.push(`已移除：${describe(node)}`)
  for (const node of current.nodes) {
    const prior = before.get(node.id)
    if (!prior) { result.push(`已新增：${describe(node)}`); continue }
    const fields: string[] = []
    if (node.title !== prior.title) fields.push('名称')
    if (node.note !== prior.note) fields.push('私有备注')
    if (node.parent_id !== prior.parent_id) fields.push('父节点')
    if (node.x !== prior.x || node.y !== prior.y) fields.push('画布位置')
    if (node.reference_unavailable !== prior.reference_unavailable || (node.concept_id && prior.concept_id && node.concept_id !== prior.concept_id)) fields.push('公共引用状态')
    if (fields.length) result.push(`已修改：${describe(node)} · ${fields.join('、')}`)
  }
  return result
}

function serverChanges(result: TreeDiff): string[] {
  return result.changes.map(({ kinds, before, after }) => {
    const visiblePositionChanged = (before?.canvas_x ?? 0) !== (after?.canvas_x ?? 0) || (before?.canvas_y ?? 0) !== (after?.canvas_y ?? 0)
    const parts: string[] = []
    if (kinds.includes('added')) parts.push('新增节点')
    if (kinds.includes('removed')) parts.push('移除节点')
    if (kinds.includes('structure')) parts.push('层级或同级顺序变更')
    if (kinds.includes('content')) {
      if (before?.title !== after?.title) parts.push(`名称：${before?.title ?? '无'} → ${after?.title ?? '无'}`)
      if (before?.note !== after?.note) parts.push(`私有备注：${before?.note || '空'} → ${after?.note || '空'}`)
      if (before?.reference_unavailable !== after?.reference_unavailable || before?.concept_id !== after?.concept_id) parts.push('公共引用状态变化（按当前权限投影）')
    }
    if (kinds.includes('position') && visiblePositionChanged) parts.push(`画布位置：${before?.canvas_x ?? 0}, ${before?.canvas_y ?? 0} → ${after?.canvas_x ?? 0}, ${after?.canvas_y ?? 0}`)
    return parts.length ? `${after?.title ?? before?.title ?? '节点'}：${parts.join('；')}` : ''
  }).filter(Boolean)
}

export function TreeHistory({ tree, baseRevision, dirty, scenario, onRestored }: {
  tree: PersonalTree; baseRevision: number; dirty: boolean; scenario: Scenario
  onRestored: (tree: PersonalTree) => void
}) {
  const [open, setOpen] = useState(false)
  const [versions, setVersions] = useState<RevisionSummary[]>([])
  const [selected, setSelected] = useState<number | null>(null)
  const [diff, setDiff] = useState<string[]>([])
  const [diffReady, setDiffReady] = useState(false)
  const [cursor, setCursor] = useState<number | null>(null)
  const [reason, setReason] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [restoreKey, setRestoreKey] = useState<string | null>(null)
  const [headVersion, setHeadVersion] = useState<number | null>(baseRevision)
  const [conflicted, setConflicted] = useState(false)
  const conflictStatus = useRef<HTMLParagraphElement>(null)
  const selectionRequest = useRef(0)
  useEffect(() => { setVersions([]); setSelected(null); setDiff([]); setDiffReady(false); setCursor(null); setMessage(''); setRestoreKey(null) }, [tree.tree_id, scenario])
  useEffect(() => { selectionRequest.current += 1; setHeadVersion(baseRevision); setConflicted(false); setSelected(null); setDiff([]); setDiffReady(false); setRestoreKey(null) }, [baseRevision])
  async function load() {
    setBusy(true); setMessage('正在读取版本…')
    try {
      const latest = conflicted || headVersion === null ? await personalTrees.get(tree.tree_id, scenario) : null
      const result = await personalTrees.versions(tree.tree_id, scenario)
      if (latest) setHeadVersion(latest.revision)
      setVersions(result.items); setCursor(result.next_cursor)
      setMessage(latest && selected !== null
        ? `服务端当前为修订 ${latest.revision}。请重新比较所选来源后再确认。`
        : result.items.length ? `${isMock ? '合成' : ''}历史已读取` : '没有可查看的历史版本')
    } catch { setVersions([]); setMessage('无法读取版本；请稍后重试') }
    finally { setBusy(false) }
  }
  async function more() {
    if (cursor === null || busy) return
    setBusy(true); setMessage('正在读取更早版本…')
    try { const page = await personalTrees.versions(tree.tree_id, scenario, cursor); setVersions((current) => [...current, ...page.items]); setCursor(page.next_cursor); setMessage('更早版本已读取') }
    catch { setMessage('续读失败；已显示的版本仍保留') }
    finally { setBusy(false) }
  }
  async function toggle() { if (!open && historyContractReady) await load(); if (!open && !historyContractReady) setMessage('真实版本接口尚未启用'); setOpen(!open) }
  const source = versions.find((item) => item.version === selected)
  async function select(version: number) {
    if (headVersion === null) return
    const requestId = ++selectionRequest.current
    setSelected(version); setDiff([]); setDiffReady(false); setRestoreKey(null); setMessage('正在读取差异…')
    try {
      if (version === headVersion) { setDiffReady(true); setConflicted(false); setMessage('当前版本已选中'); return }
      if (isMock) { const old = await personalTrees.revision(tree.tree_id, version, scenario); if (requestId !== selectionRequest.current) return; setDiff(changes(tree, old)) }
      else {
        const result: TreeDiff = await personalTrees.diff(tree.tree_id, version, headVersion, scenario)
        if (requestId !== selectionRequest.current) return
        if (result.current_version !== headVersion) throw new Error('当前修订已变化')
        setDiff(serverChanges(result))
      }
      if (requestId === selectionRequest.current) { setDiffReady(true); setConflicted(false); setMessage('差异已按当前授权读取') }
    } catch { if (requestId === selectionRequest.current) { setDiff([]); setDiffReady(false); setMessage('差异读取失败；不能据此恢复，请重试') } }
  }
  async function restore() {
    if (!source || dirty || !diffReady || !historyContractReady || !reason.trim() || headVersion === null || source.version >= headVersion) return
    if (!window.confirm(`确认将修订 ${source.version} 的内容恢复为新修订？旧版本和现有分享不会被覆盖。`)) return
    setBusy(true); setMessage('正在恢复…')
    const key = restoreKey ?? crypto.randomUUID()
    setRestoreKey(key)
    try {
      const restored = await personalTrees.restore(tree.tree_id, source.version, headVersion, reason.trim(), scenario, key)
      onRestored(restored); setSelected(null); setDiffReady(false); setRestoreKey(null)
      setMessage(`已恢复为${isMock ? '合成' : ''}修订 ${restored.revision}；旧版本仍在`)
      try { const page = await personalTrees.versions(tree.tree_id, scenario); setVersions(page.items); setCursor(page.next_cursor) }
      catch { setVersions([]); setMessage(`已恢复修订 ${restored.revision}；历史列表暂不可读取，请重新读取。`) }
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        selectionRequest.current += 1; setDiffReady(false); setDiff([]); setConflicted(true); setHeadVersion(null); setVersions([]); setRestoreKey(null)
        setMessage('树已有新修订；旧确认已停用。正在读取最新版本，本地编辑与所选来源仍保留。')
        requestAnimationFrame(() => conflictStatus.current?.focus())
        try {
          const latest = await personalTrees.get(tree.tree_id, scenario)
          const page = await personalTrees.versions(tree.tree_id, scenario)
          setHeadVersion(latest.revision); setVersions(page.items); setCursor(page.next_cursor)
          setMessage(`服务端当前为修订 ${latest.revision}。请重新比较所选来源后再确认；本地编辑仍保留。`)
        } catch { setMessage('最新版本暂不可读取；旧确认保持停用。请重新读取历史后再处理，本地编辑仍保留。') }
      } else setMessage('恢复失败。当前选择和本地编辑均保留，请重试。')
    } finally { setBusy(false) }
  }
  return <section className="tree-history" aria-label="版本历史与恢复">
    <button className="button" type="button" aria-expanded={open} onClick={toggle}>版本历史与恢复</button>
    {open && <div className="tree-history-body"><h2>版本历史</h2>
      <p>{isMock ? '合成版本演示；恢复只更新当前浏览器的演示数据。' : historyContractReady ? '历史按当前作者权限读取；恢复生成新修订，不改变已有分享。' : '真实版本接口尚未固定。当前只能编辑和保存现有树；此处不读取或恢复真实历史。'}</p>
      <p ref={conflictStatus} role="status" aria-live="polite" tabIndex={-1}>{message}</p>
      {historyContractReady && <><button className="button" type="button" disabled={busy} onClick={load}>重新读取历史</button>
        <div className="tree-history-grid"><div><h3>选择旧修订</h3><ul>{versions.map((item) => <li key={item.version}><button type="button" className={selected === item.version ? 'active' : ''} disabled={busy || headVersion === null} onClick={() => void select(item.version)}>修订 {item.version}{item.version === headVersion ? ' · 服务端当前版' : ''} · {item.title}{!item.title_is_exact ? '（旧版树名待核）' : ''}</button></li>)}</ul>{cursor !== null && <button className="button" type="button" disabled={busy} onClick={() => void more()}>继续读取更早版本</button>}</div>
          <div><h3>与服务端当前修订 {headVersion ?? '读取中'} 比较</h3>{source ? <><p>比较修订 {source.version} 与服务端当前修订 {headVersion ?? '读取中'}。变更按稳定节点识别；受限公共引用仅显示状态。</p>{conflicted && <button className="button" type="button" disabled={busy || headVersion === null} onClick={() => void select(source.version)}>重新比较所选来源与最新修订</button>}<ul>{diffReady ? diff.length ? diff.map((item, index) => <li key={`${index}:${item}`}>{item}</li>) : <li>结构、内容与位置无差异</li> : <li>差异尚未成功读取</li>}</ul><label>恢复理由 <input value={reason} maxLength={500} onChange={(event) => { setReason(event.target.value); setRestoreKey(null) }} placeholder="例如：恢复误删前的结构" /></label><button className="button primary" type="button" disabled={busy || dirty || !diffReady || !reason.trim() || headVersion === null || source.version >= headVersion} onClick={restore}>确认恢复为新修订</button>{dirty && <p role="status">本地有未保存编辑。先保存或取消编辑后才能恢复；本地输入仍保留。</p>}</> : <p>{conflicted ? '所选来源仍保留；请等待最新版本读取后重新比较。' : '请选择修订查看差异。'}</p>}</div></div></>}
    </div>}
  </section>
}
