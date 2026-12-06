import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router'
import { ApiError, api } from '../../api/client'
import { isMock } from '../../api/mode'
import type { Me, PackageDecisionInput, PackageOps } from '../../api/types'
import { useScenario } from '../account/ScenarioContext'
import { PackagePreview } from './PackagePreview'

const stateNames: Record<string, string> = {
  candidate_unreviewed: '候选待发起审核',
  pending_professional: '待领域专业审核',
  pending_admin: '待系统管理员复核',
  approved_internal: '内部审核通过（未发布）',
  rejected: '审核未通过',
  review_invalid: '摘要变化，原审核失效',
}
const stageNames: Record<string, string> = { professional: '领域专业审核', admin: '系统管理员复核' }
const decisionNames: Record<string, string> = { approve: '通过', reject: '退回' }
const label = (value: string, names: Record<string, string>) => names[value] ?? `未知状态（${value}）`
const message = (error: unknown) => error instanceof ApiError ? error.message : '暂时无法连接服务，请重试。'

function Unavailable() {
  return <div className="simple-page"><h1>候选包审核</h1><div className="state">此演示模式不模拟运营审核或正式资格。请在真实同源服务中查看。</div></div>
}

export function PackageListPage() {
  const { scenario } = useScenario()
  const [items, setItems] = useState<PackageOps[]>([])
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  useEffect(() => {
    if (isMock) return
    let active = true
    api.opsPackages(scenario).then((page) => { if (active) setItems(page.items) })
      .catch((failure) => { if (active) setError(message(failure)) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [scenario])
  if (isMock) return <Unavailable />
  return <div className="simple-page kb-ops"><div className="eyebrow">OPERATIONS / CANDIDATES</div><h1>候选知识包</h1><p>这里只展示当前账号可查看的候选包和内部审核状态。审核通过不等于公开发布。</p>
    {loading ? <div className="state" role="status">正在读取候选包…</div> : error ? <div className="state" role="alert">{error}</div> : items.length ? <div className="ops-list">{items.map((item) => <Link className="ops-card" key={item.package_id} to={`/app/ops/kb/packages/${encodeURIComponent(item.package_id)}`}><strong>{item.package_id}</strong><span>{label(item.state, stateNames)}</span><small>领域：{item.domains.join('、') || '未标注'} · 摘要 {item.digest_sha256.slice(0, 12)}…</small></Link>)}</div> : <div className="empty">当前没有可查看的候选包。</div>}
  </div>
}

export function PackageDetailPage() {
  const { packageId = '' } = useParams()
  const { scenario } = useScenario()
  const [packageView, setPackageView] = useState<PackageOps | null>(null)
  const [loadedId, setLoadedId] = useState('')
  const [me, setMe] = useState<Me | null>(null)
  const [error, setError] = useState('')
  const [actionError, setActionError] = useState('')
  const [loading, setLoading] = useState(true)
  const [pending, setPending] = useState(false)
  const [revision, setRevision] = useState(0)
  const [previewReadyKey, setPreviewReadyKey] = useState('')
  const [domain, setDomain] = useState('')
  const [reason, setReason] = useState('')
  const [evidence, setEvidence] = useState('')
  const previewRechecked = useRef('')
  const heading = useRef<HTMLHeadingElement>(null)
  const loadingStatus = useRef<HTMLDivElement>(null)
  const errorStatus = useRef<HTMLDivElement>(null)
  const focusAfterRead = useRef(true)
  const currentRouteId = useRef(packageId)
  useEffect(() => {
    if (isMock) return
    let active = true
    if (currentRouteId.current !== packageId) {
      currentRouteId.current = packageId
      focusAfterRead.current = true
      setActionError('')
    }
    setLoading(true); setError(''); setPreviewReadyKey('')
    Promise.all([api.opsPackage(packageId, scenario), api.me(scenario)])
      .then(([detail, account]) => { if (active) { setPackageView(detail); setMe(account); setLoadedId(packageId) } })
      .catch((failure) => { if (active) { setPackageView(null); setLoadedId(packageId); setError(failure instanceof ApiError && failure.status === 404 ? '该候选包不存在，或当前账号不可查看。' : message(failure)) } })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [packageId, scenario, revision])

  useEffect(() => {
    if (!focusAfterRead.current) return
    if (loading || loadedId !== packageId) loadingStatus.current?.focus()
    else {
      if (error || !packageView || !me) errorStatus.current?.focus()
      else heading.current?.focus()
      focusAfterRead.current = false
    }
  }, [loading, loadedId, packageId, packageView, me, error])

  function refreshDetail() {
    focusAfterRead.current = true
    setLoading(true)
    setRevision((value) => value + 1)
  }

  if (isMock) return <Unavailable />
  if (loading || loadedId !== packageId) return <div className="simple-page"><div ref={loadingStatus} tabIndex={-1} className="state" role="status">正在读取候选包…</div></div>
  if (error || !packageView || !me) return <div className="simple-page"><div ref={errorStatus} tabIndex={-1} className="state" role="alert">{actionError && <p>{actionError}</p>}<p>{error || '暂时无法读取候选包。'}</p><button className="button" type="button" onClick={refreshDetail}>重新读取详情</button> <Link to="/app/ops/kb/packages">返回列表</Link></div></div>

  const capabilities = me.account.capabilities
  const canBegin = packageView.state === 'candidate_unreviewed' && capabilities.includes('kb_candidate_edit')
  const availableDomains = packageView.domains.filter((item) =>
    !packageView.decisions.some((decision) => decision.stage === 'professional' && decision.domain_code === item) &&
    me.account.read_level === 'L3' && me.account.domain_qualifications.includes(`${item}:L3`))
  const canProfessional = packageView.state === 'pending_professional' && capabilities.includes('professional_review') && availableDomains.length > 0
  const canAdmin = packageView.state === 'pending_admin' && capabilities.includes('admin_review')
  const canPreview = capabilities.includes('kb_candidate_edit') || capabilities.includes('admin_review')
  const reviewActionsEnabled = !canPreview || previewReadyKey === `${packageId}:${packageView.digest_sha256}`
  const chosenDomain = availableDomains.includes(domain) ? domain : availableDomains[0]

  async function perform(action: () => Promise<PackageOps>) {
    setPending(true); setActionError('')
    try { const updated = await action(); setPackageView(updated); setReason(''); setEvidence('') }
    catch (failure) {
      setActionError(failure instanceof ApiError && failure.status === 409 ? '候选摘要或审核状态已变化。请核对刚更新的详情后再操作。' : message(failure))
      if (failure instanceof ApiError && failure.status === 409) refreshDetail()
    } finally { setPending(false) }
  }

  function decide(event: FormEvent, decision: 'approve' | 'reject') {
    event.preventDefault()
    if (!packageView || !reviewActionsEnabled) return
    const refs = evidence.split(/\r?\n/).map((item) => item.trim()).filter(Boolean)
    if (!reason.trim() || !refs.length) { setActionError('请填写审核理由和至少一条证据引用。'); return }
    const input: PackageDecisionInput = { expected_digest: packageView.digest_sha256, decision, reason: reason.trim(), evidence_refs: refs }
    if (canProfessional && chosenDomain) void perform(() => api.professionalPackageDecision(packageId, chosenDomain, input))
    else if (canAdmin) void perform(() => api.adminPackageDecision(packageId, input))
  }

  return <div className="simple-page kb-ops"><Link className="back" to="/app/ops/kb/packages">← 返回候选列表</Link><div className="eyebrow">INTERNAL REVIEW / CANDIDATE</div><h1 ref={heading} tabIndex={-1} aria-describedby={actionError ? 'package-action-error' : undefined}>{packageView.package_id}</h1>{actionError && <div id="package-action-error" className="state" role="alert">{actionError}</div>}<p>候选包摘要与内部审核记录；本页动作仅用于内部复审，不授权公开发布。</p>
    <div className="info-card"><p>当前状态 <strong>{label(packageView.state, stateNames)}</strong></p><p>涉及领域 <strong>{packageView.domains.join('、') || '未标注'}</strong></p><p>内容摘要（SHA-256）</p><code className="digest">{packageView.digest_sha256}</code><p>公开发布数 <strong>{packageView.publications}</strong></p></div>
    {packageView.state === 'review_invalid' && <div className="state" role="alert"><h2>原审核已失效</h2><p>候选摘要已变化。必须重新核对候选包及服务端审核状态；本页不会沿用旧决定。</p></div>}
    {canPreview && <PackagePreview packageId={packageId} digest={packageView.digest_sha256} scenario={scenario} onReady={() => setPreviewReadyKey(`${packageId}:${packageView.digest_sha256}`)} onRefresh={refreshDetail} onInvalidate={() => {
      const key = `${packageId}:${packageView.digest_sha256}`
      if (previewRechecked.current === key) { focusAfterRead.current = true; setPackageView(null); setError('候选预览持续不可读取，请返回列表后重试。') }
      else { previewRechecked.current = key; refreshDetail() }
    }} />}
    <section className="ops-section"><h2>审核记录</h2>{packageView.decisions.length ? <ul>{packageView.decisions.map((item, index) => <li key={`${item.stage}-${item.domain_code}-${index}`}>{label(item.stage, stageNames)} · {item.domain_code} · {label(item.decision, decisionNames)} · 审核人 {item.actor_id}</li>)}</ul> : <p className="empty">暂无有效审核决定。</p>}</section>
    {canPreview && !reviewActionsEnabled && <div className="state" role="status">预览尚未核对，内部审核操作暂不可用；请等待读取或刷新详情。此处仅为界面保护，服务端仍独立验权。</div>}
    {canBegin && <section className="ops-section"><h2>发起内部审核</h2><p>提交时会带上当前摘要，服务端将再次核对作者角色及包状态。仅内部复审，不授权发布。</p><button className="button primary" disabled={pending || !reviewActionsEnabled} onClick={() => void perform(() => api.beginPackageReview(packageId, packageView.digest_sha256))}>发起内部审核</button></section>}
    {(canProfessional || canAdmin) && <form className="ops-section ops-form" onSubmit={(event) => decide(event, 'approve')}><h2>{canProfessional ? '领域专业审核' : '系统管理员复核'}</h2>{canProfessional && <label>审核领域 <select value={chosenDomain} onChange={(event) => setDomain(event.target.value)}>{availableDomains.map((item) => <option key={item} value={item}>{item}</option>)}</select></label>}<label>审核理由 <textarea required maxLength={2000} value={reason} onChange={(event) => setReason(event.target.value)} disabled={!reviewActionsEnabled} /></label><label>证据引用（每行一条） <textarea required value={evidence} onChange={(event) => setEvidence(event.target.value)} disabled={!reviewActionsEnabled} /></label><div className="ops-actions"><button className="button primary" disabled={pending || !reviewActionsEnabled} type="submit">通过内部审核</button><button className="button" disabled={pending || !reviewActionsEnabled} type="button" onClick={(event) => decide(event, 'reject')}>退回</button></div><p>所有动作由服务端重新检查资格、身份分离、摘要和 CSRF；内部通过不会公开内容。</p></form>}
  </div>
}
