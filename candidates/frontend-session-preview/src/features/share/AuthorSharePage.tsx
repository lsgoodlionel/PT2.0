import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { ApiError } from '../../api/client'
import { isMock } from '../../api/mode'
import { useScenario } from '../account/ScenarioContext'
import { personalTrees, treeErrorMessage } from '../personalTree/transport'
import type { PersonalTree } from '../personalTree/model'
import { addSyntheticGrant, revokeSyntheticGrant, syntheticGrants, syntheticProjection, type SyntheticGrant } from './authorMock'
import { authorShares, type AuthorPreview, type AuthorShareItem, type InviteInput } from './authorTransport'
import { localTimeLabel, localTimeZoneLabel } from './timeLabel'

const authorContractReady = import.meta.env.VITE_AUTHOR_SHARE_V1 === 'enabled'
const termContractReady = import.meta.env.VITE_SHARE_TERM_R12 === 'enabled'
function expiryText(value: string | null | undefined): string {
  if (value === undefined) return '期限未提供'
  if (value === null) return '无自动到期'
  return `到期：${localTimeLabel(value)}`
}

export function AuthorSharePage() {
  if (!isMock) return <RealAuthorSharePage />
  const { treeId = '' } = useParams()
  const { scenario } = useScenario()
  const [tree, setTree] = useState<PersonalTree | null>(null)
  const [branchId, setBranchId] = useState('')
  const [allowCopy, setAllowCopy] = useState(false)
  const [allowExport, setAllowExport] = useState(false)
  const [grants, setGrants] = useState<SyntheticGrant[]>([])
  const [status, setStatus] = useState('正在读取个人树…')
  const [previewOpen, setPreviewOpen] = useState(false)
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    let active = true
    setTree(null); setPreviewOpen(false); setStatus('正在读取个人树…')
    personalTrees.get(treeId, scenario).then((value) => {
      if (!active) return
      setTree(value); setBranchId(value.root_id); setGrants(isMock ? syntheticGrants().filter((item) => item.tree_id === treeId) : [])
      setStatus(isMock ? '合成作者操作；未向真实读者授予权限。' : '已读取私有树；作者分享服务的选择与预览合同尚待接入。')
    }).catch((failure) => { if (active) setStatus(treeErrorMessage(failure)) })
    return () => { active = false }
  }, [treeId, scenario])
  useEffect(() => { if (tree) heading.current?.focus() }, [tree?.tree_id])
  const projection = useMemo(() => isMock && tree && branchId ? syntheticProjection(tree, branchId, allowCopy, allowExport, 'synthetic-preview') : null, [tree, branchId, allowCopy, allowExport])
  const selectedTitle = tree?.nodes.find((node) => node.id === branchId)?.title ?? ''

  function invite() {
    if (!isMock || !tree || !previewOpen) return
    const grant = addSyntheticGrant(tree, branchId, allowCopy, allowExport)
    setGrants((current) => [grant, ...current]); setStatus('已建立合成分享。切换到合成读者身份可核对读者页面；未执行真实邀请。')
    setPreviewOpen(false)
  }
  function revoke(id: string) {
    if (!isMock) return
    revokeSyntheticGrant(id); setGrants((current) => current.map((item) => item.share_id === id ? { ...item, revoked: true } : item))
    setStatus('合成分享已撤回；读者重新核对后将无法访问。')
  }

  return <div className="simple-page author-share"><Link className="back" to={`/app/my-trees/${encodeURIComponent(treeId)}`}>← 返回个人树</Link>
    <div className="eyebrow">PERSONAL TREE / {isMock ? '合成作者演示' : '作者分享'}</div>
    <h1 ref={heading} tabIndex={-1}>分享个人树快照</h1>
    <p role="status">{status}</p>
    {!tree ? <div className="state">未载入可编辑的个人树。<Link to="/app/my-trees">返回我的知识库</Link></div> : <>
      <p>当前私树修订 {tree.revision}。选择整树或分支，分享后固定这一修订；私有备注、画布位置、未选分支和历史默认排除。</p>
      <div className="author-share-grid"><section className="author-share-form" aria-label="分享范围和许可">
        <h2>1. 选择范围与读者</h2>
        <label>共享范围 <select value={branchId} onChange={(event) => { setBranchId(event.target.value); setPreviewOpen(false) }}>{tree.nodes.map((node) => <option key={node.id} value={node.id}>{node.id === tree.root_id ? '整树 · ' : '分支 · '}{node.title}</option>)}</select></label>
        <label>指定读者 <select disabled={!isMock} defaultValue="synthetic-reader"><option value="synthetic-reader">{isMock ? '合成读者 B（已核验夹具）' : '等待安全读者选择接口'}</option></select></label>
        <fieldset><legend>读者许可</legend><label><input type="checkbox" checked readOnly /> 查看</label><label><input type="checkbox" checked={allowExport} onChange={(event) => { setAllowExport(event.target.checked); setPreviewOpen(false) }} /> 下载 JSON</label><label><input type="checkbox" checked={allowCopy} onChange={(event) => { setAllowCopy(event.target.checked); setPreviewOpen(false) }} /> 复制到个人树</label></fieldset>
        <button className="button" disabled={!isMock} onClick={() => setPreviewOpen(true)}>预览读者视图</button>
        {!isMock && <p className="author-wait">真实邀请暂不可提交：当前合同没有受权读者选择和服务端预览接口。不会通过输入邮箱或猜测账号 ID 创建授权。</p>}
      </section><section className="author-share-preview" aria-label="读者预览">
        <h2>2. 核对快照</h2>
        {!previewOpen || !projection ? <p>先选择范围与许可，再打开读者预览。</p> : <><p className="author-wait">合成结构示意，未调用真实服务端投影，不代表实际读者权限。</p><p>固定修订 {projection.tree_version} · {selectedTitle} · {projection.nodes.length} 个节点</p><ul>{projection.nodes.map((node) => <li key={node.id}>{node.title}{node.reference_unavailable && <small> · 公共引用需在读者访问时重新核权</small>}</li>)}</ul><p>可下载：{allowExport ? '是' : '否'}；可复制：{allowCopy ? '是' : '否'}</p><button className="button primary" onClick={invite}>建立合成分享</button></>}
      </section></div>
      <section className="author-share-list" aria-label="已有分享"><h2>3. 分享与撤回</h2>{isMock ? grants.length ? <ul>{grants.map((grant) => <li key={grant.share_id}><div><strong>{grant.snapshot.nodes[0]?.title}</strong><small>修订 {grant.snapshot.tree_version} · {grant.recipient_label} · {grant.revoked ? '已撤回' : '已分享'}</small></div><div>{!grant.revoked && <><Link className="button" to={`/app/shared/${encodeURIComponent(grant.share_id)}`}>读者页面</Link><button className="button" onClick={() => revoke(grant.share_id)}>撤回合成分享</button></>}</div></li>)}</ul> : <p>暂无合成分享。创建后会在当前演示会话列出。</p> : <p className="author-wait">作者分享列表接口尚未提供。不能仅凭本地历史推断服务器上的有效分享，也不展示可能过期的撤回按钮。</p>}</section>
    </>}
  </div>
}

function RealAuthorSharePage() {
  const { treeId = '' } = useParams()
  const { scenario } = useScenario()
  const [tree, setTree] = useState<PersonalTree | null>(null)
  const [branchId, setBranchId] = useState('')
  const [code, setCode] = useState('')
  const [allowCopy, setAllowCopy] = useState(false)
  const [allowExport, setAllowExport] = useState(false)
  const [preview, setPreview] = useState<AuthorPreview | null>(null)
  const [expiresLocal, setExpiresLocal] = useState('')
  const [items, setItems] = useState<AuthorShareItem[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [existing, setExisting] = useState<AuthorPreview | null>(null)
  const [createdShareId, setCreatedShareId] = useState('')
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('正在读取个人树…')
  const inviteKey = useRef<string | null>(null)
  const revokeKey = useRef<{ id: string; key: string } | null>(null)
  const request = useRef(0)
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    let active = true
    setTree(null); setPreview(null); setItems([]); setExisting(null); setCreatedShareId(''); setStatus('正在读取个人树…')
    personalTrees.get(treeId, scenario).then((value) => {
      if (!active) return
      setTree(value); setBranchId(value.root_id)
      setStatus(authorContractReady ? '已读取私有树。分享预览将由服务端按指定读者权限生成。' : '作者分享接口仍在冻结中；当前不开放真实邀请。')
    }).catch((failure) => { if (active) setStatus(treeErrorMessage(failure)) })
    return () => { active = false }
  }, [treeId, scenario])
  useEffect(() => { if (tree) heading.current?.focus() }, [tree?.tree_id])
  useEffect(() => {
    if (!authorContractReady || !tree) return
    let active = true
    authorShares.list(treeId, scenario).then((value) => { if (active) { setItems(value.items); setCursor(value.next_cursor) } }).catch(() => { if (active) setStatus('分享列表暂时无法读取；本地不显示旧记录。') })
    return () => { active = false }
  }, [treeId, scenario, tree?.tree_id])
  function resetPreview() { request.current += 1; setPreview(null); setExisting(null); inviteKey.current = null }
  function readerLink(shareId: string) { return `${window.location.origin}/app/shared/${encodeURIComponent(shareId)}` }
  async function copyReaderLink(shareId: string) {
    try { await navigator.clipboard.writeText(readerLink(shareId)); setStatus('读者链接已复制。请仅交给这次指定的读者；打开时仍会核对当前授权。') }
    catch { setStatus('复制未完成。请从页面选取读者链接交给指定读者。') }
  }
  function input(): InviteInput { return { expected_version: tree!.revision, branch_root_id: branchId, receive_code: code.trim(), allow_copy: allowCopy, allow_export: allowExport, ...(termContractReady ? { expires_at: expiresLocal ? new Date(expiresLocal).toISOString() : null } : {}) } }
  async function showPreview() {
    if (!tree || !code.trim() || busy) return
    if (expiresLocal && (!Number.isFinite(new Date(expiresLocal).getTime()) || new Date(expiresLocal).getTime() <= Date.now())) { setStatus('请选择未来的分享期限。'); return }
    const current = ++request.current
    setPreview(null); setBusy(true); setStatus('正在按指定读者权限生成服务端预览…')
    try {
      const expected = input()
      const value = await authorShares.preview(treeId, expected)
      if (value.tree_version !== expected.expected_version || value.branch_root_id !== expected.branch_root_id ||
          value.allow_copy !== expected.allow_copy || value.allow_export !== expected.allow_export || (termContractReady && value.expires_at !== expected.expires_at)) throw new Error('预览与当前选择不一致，请重新读取')
      if (current === request.current) { setPreview(value); setStatus('预览已按当前授权生成。提交前请核对范围与读者标签。') }
    } catch (failure) { if (current === request.current) setStatus(failure instanceof ApiError && failure.status === 404 ? '预览未完成：当前树或领取码不可用。请读者核对或重新生成领取码。' : `预览未完成：${treeErrorMessage(failure)}`) }
    finally { setBusy(false) }
  }
  async function invite() {
    if (!tree || !preview || busy) return
    const key = inviteKey.current ?? crypto.randomUUID(); inviteKey.current = key
    setBusy(true); setStatus('正在创建固定修订分享…')
    try {
      const created = await authorShares.invite(treeId, input(), key)
      inviteKey.current = null; setCode(''); setPreview(null); setCreatedShareId(created.share_id)
      setStatus(`已创建修订 ${created.tree_version} 的分享；请将读者链接交给本次指定的读者。`)
      try {
        const listing = await authorShares.list(treeId, scenario)
        setItems(listing.items); setCursor(listing.next_cursor)
      } catch { setItems([]); setCursor(null); setStatus(`已创建修订 ${created.tree_version} 的分享；列表暂不可读取，请刷新后核对。`) }
    } catch (failure) { setStatus(`分享未确认：${treeErrorMessage(failure)}。重试同一提交会沿用幂等键。`) }
    finally { setBusy(false) }
  }
  async function more() {
    if (!cursor || busy) return
    setBusy(true)
    try { const page = await authorShares.list(treeId, scenario, cursor); setItems((current) => [...current, ...page.items]); setCursor(page.next_cursor) }
    catch (failure) { setStatus(`续读失败：${treeErrorMessage(failure)}`) }
    finally { setBusy(false) }
  }
  async function refreshList() {
    if (busy) return
    setBusy(true)
    try {
      const page = await authorShares.list(treeId, scenario)
      setItems(page.items); setCursor(page.next_cursor); setStatus('已按当前会话重新读取分享列表。')
    } catch (failure) { setItems([]); setCursor(null); setStatus(`列表仍不可读取：${treeErrorMessage(failure)}。已创建的分享不会因此重复提交。`) }
    finally { setBusy(false) }
  }
  async function inspect(item: AuthorShareItem) {
    setExisting(null); setBusy(true)
    try { setExisting(await authorShares.ownerPreview(item.share_id, scenario)); setStatus('已按当前读者权限重新读取此分享预览。') }
    catch (failure) { setStatus(`预览失败：${treeErrorMessage(failure)}`) }
    finally { setBusy(false) }
  }
  async function revoke(item: AuthorShareItem) {
    if (busy || !window.confirm('撤回后，读者后续读取、下载与复制都会失效。确认撤回此分享吗？')) return
    const key = revokeKey.current?.id === item.share_id ? revokeKey.current.key : crypto.randomUUID()
    revokeKey.current = { id: item.share_id, key }; setBusy(true)
    try {
      const result = await authorShares.revoke(item.share_id, key)
      if (result.share_id !== item.share_id || result.revoked !== true) throw new Error('撤回响应与请求不一致')
      revokeKey.current = null; setExisting(null); setCreatedShareId((current) => current === item.share_id ? '' : current)
      setItems((current) => current.map((entry) => entry.share_id === item.share_id ? { ...entry, revoked: true } : entry))
      setStatus('分享已撤回。已下载的本地文件和已复制的个人树无法远程收回。')
    } catch (failure) { setStatus(`撤回未确认：${treeErrorMessage(failure)}。重试同一动作会沿用幂等键。`) }
    finally { setBusy(false) }
  }
  return <div className="simple-page author-share"><Link className="back" to={`/app/my-trees/${encodeURIComponent(treeId)}`}>← 返回个人树</Link><div className="eyebrow">PERSONAL TREE / AUTHOR</div><h1 ref={heading} tabIndex={-1}>分享个人树快照</h1><p role="status">{status}</p>{createdShareId && <div className="export-boundary"><p>本次指定读者的受权地址；打开时仍会重新核对登录与分享许可。</p><code className="reader-share-link">{readerLink(createdShareId)}</code><p><button className="button" type="button" onClick={() => void copyReaderLink(createdShareId)}>复制读者链接</button></p></div>}
    {!tree ? <div className="state">个人树尚未载入。<Link to="/app/my-trees">返回我的知识库</Link></div> : <><p>当前已保存修订 {tree.revision}。分享后固定选中分支；私有笔记、画布位置与未选内容不会进入读者快照。</p>
      <div className="author-share-grid"><section className="author-share-form"><h2>1. 选择范围与读者</h2><label>共享范围 <select value={branchId} disabled={!authorContractReady || busy} onChange={(event) => { setBranchId(event.target.value); resetPreview() }}>{tree.nodes.map((node) => <option key={node.id} value={node.id}>{node.id === tree.root_id ? '整树 · ' : '分支 · '}{node.title}</option>)}</select></label>
        <label>读者一次性领取码 <input type="password" autoComplete="off" value={code} disabled={!authorContractReady || busy} onChange={(event) => { setCode(event.target.value); resetPreview() }} placeholder="由已核验读者提供，不输入邮箱" /></label><Link to="/app/share-receive-code">读者如何生成领取码</Link>
        <fieldset><legend>读者许可</legend><label><input type="checkbox" checked readOnly /> 查看</label><label><input type="checkbox" checked={allowExport} disabled={!authorContractReady || busy} onChange={(event) => { setAllowExport(event.target.checked); resetPreview() }} /> 下载 JSON</label><label><input type="checkbox" checked={allowCopy} disabled={!authorContractReady || busy} onChange={(event) => { setAllowCopy(event.target.checked); resetPreview() }} /> 复制到个人树</label></fieldset>
        {termContractReady ? <><label>分享自动到期时间（留空则无自动到期）<input type="datetime-local" value={expiresLocal} disabled={busy} onChange={(event) => { setExpiresLocal(event.target.value); resetPreview() }} /></label><p>按当前设备时区 {localTimeZoneLabel(expiresLocal ? new Date(expiresLocal) : new Date())} 输入；读者页面将按其设备时区显示。领取码到期与分享期限独立。</p></> : <p>此版本尚不能设置分享自动到期；一次性领取码的期限与分享期限不同。</p>}
        <button className="button" disabled={!authorContractReady || busy || !code.trim()} onClick={() => void showPreview()}>按读者权限预览</button>{!authorContractReady && <p className="author-wait">BE 作者合同尚未冻结。真实邀请、预览与撤回在此版本保持关闭。</p>}</section>
        <section className="author-share-preview"><h2>2. 服务端预览</h2>{preview ? <><p>指定读者：{preview.recipient_label} · 修订 {preview.tree_version} · {preview.nodes.length} 个节点</p><ul>{preview.nodes.map((node) => <li key={node.id}>{node.title}{node.reference_unavailable && <small> · 公共引用当前不可查看</small>}</li>)}</ul><p>下载：{preview.allow_export ? '允许' : '未允许'}；复制：{preview.allow_copy ? '允许' : '未允许'}；{expiryText(preview.expires_at)}</p><button className="button primary" disabled={busy} onClick={() => void invite()}>确认向此读者分享</button></> : <p>输入读者提供的一次性领取码，再核对服务端实际投影。预览不会创建分享。</p>}</section></div>
      <section className="author-share-list"><h2>3. 已创建的分享</h2>{authorContractReady && <button className="button" disabled={busy} onClick={() => void refreshList()}>重新读取分享列表</button>}{!authorContractReady ? <p className="author-wait">作者列表接口尚待固定，页面不展示本地缓存的分享记录。</p> : items.length ? <ul>{items.map((item) => <li key={item.share_id}><div><strong>{item.branch_title}</strong><small>修订 {item.tree_version} · {item.recipient_label} · {item.revoked ? '已撤回' : item.expired ? '已到期' : '有效'} · {expiryText(item.expires_at)}</small>{!item.revoked && !item.expired && <code className="reader-share-link">{readerLink(item.share_id)}</code>}</div><div><button className="button" disabled={busy} onClick={() => void inspect(item)}>查看读者预览</button>{!item.revoked && !item.expired && <button className="button" type="button" onClick={() => void copyReaderLink(item.share_id)}>复制读者链接</button>}{!item.revoked && !item.expired && <button className="button" disabled={busy} onClick={() => void revoke(item)}>撤回</button>}</div></li>)}</ul> : <p>当前没有可查看的分享记录。</p>}{cursor && <button className="button" disabled={busy} onClick={() => void more()}>继续读取分享</button>}{existing && <div className="author-existing" role="status"><h3>当前读者预览</h3><p>{existing.recipient_label} · 修订 {existing.tree_version} · {existing.nodes.length} 个可见节点</p><ul>{existing.nodes.map((node) => <li key={node.id}>{node.title}</li>)}</ul></div>}</section>
    </>}
  </div>
}
