import { useEffect, useRef, useState } from 'react'
import { ApiError, api } from '../../api/client'
import type { PackagePreview as Preview, PreviewChangeSet, Scenario, SourceLicenseAssessment } from '../../api/types'

const kindNames: Record<string, string> = { categories: '目录', sources: '来源', concepts: '概念', placements: '收录位置', relations: '关系' }
const actionNames: Record<keyof PreviewChangeSet, string> = { added: '新增', updated: '更新', archived: '归档', unchanged: '未变' }
const actions: (keyof PreviewChangeSet)[] = ['added', 'updated', 'archived', 'unchanged']
const reasons: Record<string, string> = {
  candidate_digest_changed: '候选内容摘要与清单不一致，需重新核对候选包。',
  baseline_self_reference: '基线不能是候选包自身。',
  baseline_missing: '声明的基线包尚未找到。',
  baseline_version_conflict: '基线版本与候选声明不一致。',
  baseline_ambiguous: '有多个同版本基线，尚无法确定比较对象。',
  baseline_id_conflict: '指定的基线与候选声明的基线不一致。',
  baseline_unavailable_for_diff: '基线不可用于结构差异比较。',
  baseline_lineage_unverified: '基线来源沿革尚未核实。',
  formal_review_decisions_missing: '正式审核决定引用尚未齐备。',
  policy_unapproved: '适用政策版本尚未获批。',
}
function reasonText(code: string): string {
  if (reasons[code]) return reasons[code]
  const [prefix, kind, ...rest] = code.split(':')
  const target = rest.join(':')
  if (prefix === 'source_unverified') return `来源 ${kind} 尚未核实。`
  if (prefix === 'source_license_missing') return `来源 ${kind} 缺少许可或使用条件，不能视为已获准。`
  if (prefix === 'source_license_unconfirmed') return `来源 ${kind} 的许可仍待确认，不能视为已获准。`
  if (prefix === 'source_license_restricted') return `来源 ${kind} 的许可范围受限，需核对使用范围。`
  if (prefix === 'source_use_scope_unconfirmed') return `来源 ${kind} 的使用范围仍待确认。`
  if (prefix === 'source_license_evidence_unverified') return `来源 ${kind} 的许可依据尚未核验。`
  if (prefix === 'archive_target_missing') return `${kindNames[kind] ?? kind} ${target} 的归档目标不在基线。`
  if (prefix === 'baseline_code_omitted_without_archive') return `${kindNames[kind] ?? kind} ${target} 在候选中缺失，且未声明归档。`
  if (prefix === 'public_head_without_expected_version') return `${kindNames[kind] ?? kind} ${target} 存在公开头，缺少预期版本。`
  return '服务端报告一项待核原因，请查看审核记录。'
}

function licenseText(assessment: SourceLicenseAssessment): string {
  const status = assessment.status === 'unresolved' ? '许可未解决' : '仅有许可声明，尚未核验证据'
  const scope = assessment.use_scope_declared ? '使用范围已有声明' : '使用范围待确认'
  const details = assessment.reason_codes.map((code) => {
    if (code === 'source_license_unconfirmed') return '许可内容未确认'
    if (code === 'source_use_scope_unconfirmed') return '用途范围未确认'
    if (code === 'source_license_evidence_unverified') return '许可依据未核验'
    return '另有待核原因'
  }).join('、')
  return `来源 ${assessment.source_code} · ${status} · ${scope}${details ? ` · ${details}` : ''}`
}

function ExpandableList({ title, items }: { title: string; items: string[] }) {
  const [shown, setShown] = useState(20)
  if (!items.length) return null
  return <details className="preview-list"><summary>{title} · {items.length} 项</summary>
    <ul>{items.slice(0, shown).map((item, index) => <li key={`${item}-${index}`}>{item}</li>)}</ul>
    {shown < items.length && <button className="button" type="button" onClick={() => setShown((value) => value + 20)}>显示下 {Math.min(20, items.length - shown)} 项</button>}
    <p className="preview-count" role="status">已显示 {Math.min(shown, items.length)} / {items.length} 项</p>
  </details>
}

function ChangeGroups({ preview }: { preview: Preview }) {
  return <div className="preview-kinds">{Object.entries(preview.changes).map(([kind, set]) =>
    <details key={kind} className="preview-kind"><summary>{kindNames[kind] ?? kind} · 新增 {set.added.length} / 更新 {set.updated.length} / 归档 {set.archived.length} / 未变 {set.unchanged.length}</summary>
      <div className="preview-actions">{actions.map((action) => <ExpandableList key={action} title={actionNames[action]} items={set[action]} />)}</div>
    </details>)}</div>
}

export function PackagePreview({ packageId, digest, scenario, onRefresh, onInvalidate, onReady }: { packageId: string; digest: string; scenario: Scenario; onRefresh: () => void; onInvalidate: () => void; onReady: () => void }) {
  const [preview, setPreview] = useState<Preview | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [loadedKey, setLoadedKey] = useState('')
  const invalidate = useRef(onInvalidate)
  invalidate.current = onInvalidate
  const ready = useRef(onReady)
  ready.current = onReady
  const key = `${packageId}:${digest}`
  useEffect(() => {
    let active = true
    setLoading(true); setError(''); setPreview(null)
    api.opsPackagePreview(packageId, scenario)
      .then((data) => { if (active) { setPreview(data); setLoadedKey(key); if (data.package_id === packageId && data.digest_sha256 === digest) ready.current() } })
      .catch((failure) => {
        if (!active) return
        setPreview(null); setLoadedKey(key)
        const status = failure instanceof ApiError ? failure.status : 0
        setError([401, 403, 404].includes(status) ? '当前不可查看此候选预览。' : status === 409 ? '候选或基线已变化，请重新读取详情。' : '预览服务暂时不可用，请稍后重试。')
        if ([401, 403, 404, 409].includes(status)) invalidate.current()
      })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [packageId, digest, scenario, key])

  const valid = preview !== null && preview.package_id === packageId && preview.digest_sha256 === digest
  const unresolved = valid ? preview.source_license_assessments.filter((item) => item.status === 'unresolved').length : 0
  const declared = valid ? preview.source_license_assessments.filter((item) => item.status === 'declared_unverified').length : 0
  const canAdvance = valid && preview.can_compare && preview.publishable && preview.version_conflicts.length === 0 && preview.data_gaps.length === 0 && preview.source_license_assessments.length === 0
  const lineageStatus = valid && !preview.can_compare ? '基线待核；当前不能比较结构差异。' : valid && preview.lineage_verified ? '基线身份、版本和摘要已核对；仍须单独核对来源许可及正式审核。' : '结构可比较，但基线来源沿革待核；不能据此认定正式继承或发布资格。'
  return <section className="ops-section ops-preview" aria-labelledby="preview-title"><h2 id="preview-title">结构差异预览</h2>
    {loading || loadedKey !== key ? <div className="state" role="status">正在核对候选与基线…</div> : error ? <div className="state" role="alert"><p>{error}</p><button className="button" type="button" onClick={onRefresh}>刷新详情</button></div> : !preview ? <div className="state">暂时没有可用预览。</div> : !valid ? <div className="state" role="alert"><h3>预览摘要已变化</h3><p>预览与当前详情不一致，请重新读取候选包。</p><button className="button" type="button" onClick={onRefresh}>刷新详情</button></div> : <>
      <p>候选基准版本：{preview.base_package_version ?? '初始候选'}；比较基线：{preview.baseline_package_id ?? (preview.can_compare ? '空基线' : '待核')}。</p>
      <div className="preview-status" role="status"><p><strong>结构比较：</strong>{preview.can_compare ? '可比较；差异仅说明结构变化。' : '基线待核，暂不能比较。'}</p><p><strong>基线谱系：</strong>{lineageStatus}</p><p><strong>来源许可：</strong>{unresolved} 项未解决，{declared} 项仅有声明、未经核验证据；均不视为已获准。</p><p><strong>发布门禁：</strong>{canAdvance ? '本页不执行发布；仍须走独立发布流程。' : '仍不可发布。'}</p></div>
      {preview.can_compare ? <ChangeGroups key={key} preview={preview} /> : <div className="state" role="status"><h3>基线待核，暂不能比较</h3><p>确认基线身份、版本及候选摘要后，才能显示可靠的结构差异。</p></div>}
      <div className="preview-gaps"><h3>逐来源许可核对</h3>{preview.source_license_assessments.length ? <ExpandableList key={`${key}:licenses`} title="来源许可状态" items={preview.source_license_assessments.map(licenseText)} /> : <p>当前候选未列出来源许可状态；不据此推断已获准。</p>}</div>
      {(preview.version_conflicts.length > 0 || preview.data_gaps.length > 0) && <div className="preview-gaps"><h3>需核对事项</h3><ExpandableList key={`${key}:conflicts`} title="基线与版本" items={preview.version_conflicts.map(reasonText)} /><ExpandableList key={`${key}:gaps`} title="资料与审核" items={preview.data_gaps.map(reasonText)} /></div>}
      <p>本页只读；可比较不等于可发布。预览不代替来源许可、正式审核和发布门禁。</p>
    </>}
  </section>
}
