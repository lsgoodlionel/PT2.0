import { createContext, useContext, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Link, NavLink, Navigate, Route, Routes, useLocation, useNavigate, useParams, useSearchParams } from 'react-router'
import { ApiError, api, login, logout } from './api/client'
import { isMock } from './api/mode'
import type { Category, Concept, Direction, Relation, Scenario, TaxonomyKind } from './api/types'
import { useScenario } from './features/account/ScenarioContext'
import { loginTarget, safeReturnTarget } from './features/account/returnTarget'
import conceptTypes from './contracts/concept-types-v1.json'
import relationTypes from './contracts/relation-types-v1.json'
import { PackageDetailPage, PackageListPage } from './features/kbOps/Packages'
import { PersonalTreeEditor, PersonalTreeList } from './features/personalTree/PersonalTrees'
import { SharedSnapshotPage } from './features/share/SharedSnapshotPage'
import { AuthorSharePage } from './features/share/AuthorSharePage'
import { ReceiveCodePage } from './features/share/ReceiveCodePage'
import { SessionPreview } from './features/account/SessionPreview'
import { ExportPage } from './features/export/ExportPage'
import { PagedSection, type RestorePosition } from './features/world/PagedSection'
import { ReaderIdentity, RestoreBudgetError, activateReaderIdentity, claimAutomaticRead, clearRelationAnchors, incomingRelation, recordAutomaticRelations, relationAnchor, rememberRelation, sourceRelation, useReaderIdentity, type RelationAnchor } from './features/world/relationReturn'
import { contractVersion, seedVersion } from './mocks/v1/transport'

type LoadState<T> = { data?: T; error?: ApiError; budget?: boolean; loading: boolean; key?: string }
const NavigationFocusContext = createContext<Element | null>(null)
const sessionPreviewEnabled = isMock && import.meta.env.VITE_SESSION_PREVIEW_R28 === 'enabled'
function exportTarget(rootCategoryId: string, returnTo: string) {
  return `/app/exports?${new URLSearchParams({ root_category_id: rootCategoryId, return_to: returnTo })}`
}
function useLoad<T>(load: () => Promise<T>, keys: unknown[]): LoadState<T> {
  const key = JSON.stringify(keys)
  const [state, setState] = useState<LoadState<T>>({ loading: true, key })
  useEffect(() => {
    let active = true
    setState({ loading: true, key })
    Promise.resolve().then(load).then((data) => { if (active) setState({ data, loading: false, key }) }).catch((error: unknown) => { if (active) setState({ error: error instanceof ApiError ? error : undefined, budget: error instanceof RestoreBudgetError, loading: false, key }) })
    return () => { active = false }
  // call sites pass stable primitive dependency lists
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, keys)
  return state.key === key ? state : { loading: true, key }
}

function StateView<T>({ state, children }: { state: LoadState<T>; children: (data: T) => ReactNode }) {
  if (state.loading) return <div className="state" role="status">正在读取当前可查看内容…</div>
  if (state.error) return <ErrorView error={state.error} />
  if (!state.data) return <div className="state">暂时无法读取，请重试。</div>
  return <>{children(state.data)}</>
}

function ErrorView({ error }: { error: ApiError }) {
  const location = useLocation()
  const navigationFocus = useContext(NavigationFocusContext)
  const discoverable = error.status === 403 && error.details.discoverable === true
  const refusalHeading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    if (error.status !== 403 && error.status !== 404) return
    const heading = refusalHeading.current
    if (!heading) return
    const previousFocus = document.activeElement
    const frame = requestAnimationFrame(() => {
      if (!heading.isConnected) return
      if (navigationFocus && document.activeElement !== navigationFocus && document.activeElement !== document.body) return
      // A later keyboard action or route change takes precedence over this initial focus.
      if (document.activeElement !== previousFocus && document.activeElement !== document.body) return
      heading.focus({ preventScroll: true })
    })
    return () => cancelAnimationFrame(frame)
  }, [location.key, error.status, error.code, navigationFocus])
  if (error.status === 422 && location.pathname === '/app/search') {
    const query = new URLSearchParams(location.search).get('q')
    return <div className="state" role="alert"><h2>筛选条件无效</h2><p>当前筛选代码不受支持，请清除条件后重试。</p><Link className="button" to={query ? `/app/search?q=${encodeURIComponent(query)}` : '/app/search'}>清除筛选条件</Link></div>
  }
  if (error.status === 401) return <div className="state" role="alert"><h2>请先登录</h2><p>登录后会重新检查当前访问权限。</p><Link className="button primary" to={loginTarget(location.pathname, location.search)}>前往登录</Link></div>
  if (discoverable) return <div className="state" role="alert"><h1 ref={refusalHeading} tabIndex={-1}>当前资格无法查看</h1><p>{typeof error.details.application_hint === 'string' ? error.details.application_hint : '可在账户页查看申请条件。'}</p><Link className="button primary" to="/app/qualifications">查看资格</Link></div>
  if (error.status === 403 || error.status === 404) return <div className="state" role="alert"><h1 ref={refusalHeading} tabIndex={-1}>无法查看此内容</h1><p>该内容不存在，或当前不可访问。</p><Link to="/app/world/life">返回世界树</Link></div>
  return <div className="state" role="alert"><h2>读取失败</h2><p>{error.message}</p><button onClick={() => window.location.reload()}>重试</button></div>
}

function AutomaticBudgetView({ onManual }: { onManual: () => void }) {
  const location = useLocation()
  const navigationFocus = useContext(NavigationFocusContext)
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    const previousFocus = document.activeElement
    const frame = requestAnimationFrame(() => {
      if (!heading.current?.isConnected) return
      if (navigationFocus && document.activeElement !== navigationFocus && document.activeElement !== document.body) return
      if (document.activeElement !== previousFocus && document.activeElement !== document.body) return
      heading.current.focus({ preventScroll: true })
    })
    return () => cancelAnimationFrame(frame)
  }, [location.key, navigationFocus])
  return <div className="state" role="status"><h1 ref={heading} tabIndex={-1}>本次自动定位已达上限</h1><p>当前概念尚未重新确认。可手动读取后继续。</p><button className="button" onClick={onManual}>手动读取当前概念</button> <Link to="/app/world/life">返回世界树</Link></div>
}

function Protected({ children }: { children: ReactNode }) {
  const { scenario } = useScenario()
  const me = useLoad(() => api.me(scenario), [scenario])
  const identity = me.data ? `${me.data.account.id}:${me.data.account.auth_epoch}` : ''
  useEffect(() => { if (identity) activateReaderIdentity(identity) }, [identity])
  return <StateView state={me}>{(data) => <ReaderIdentity.Provider value={`${data.account.id}:${data.account.auth_epoch}`}>{children}</ReaderIdentity.Provider>}</StateView>
}

function Header() {
  const { scenario, setScenario } = useScenario()
  const [query, setQuery] = useState('')
  const navigate = useNavigate()
  function submit(event: FormEvent) { event.preventDefault(); navigate(`/app/search?q=${encodeURIComponent(query)}`) }
  return <>
    {isMock && <div className="notice">合成数据演示 · 契约 {contractVersion} · 样本 {seedVersion}</div>}
    <header className="header">
      <Link className="brand" to="/app/world/life"><span className="brand-mark">PT</span><span><strong>世界树</strong><small>从日常问题，走向知识全貌</small></span></Link>
      <form className="header-search" onSubmit={submit} role="search"><label className="sr-only" htmlFor="global-search">搜索知识</label><input id="global-search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索汽车、材料或工序" /><button type="submit">搜索</button></form>
      {isMock ? <label className="scenario-control">演示身份 <select value={scenario} onChange={(event) => setScenario(event.target.value as Scenario)}><option value="anonymous">未登录</option><option value="l1">L1 通识</option><option value="l3">L3 材料领域</option><option value="expired">资格已到期</option></select></label> : <Link className="button" to="/app/qualifications">账户</Link>}
    </header>
    <nav className="main-nav" aria-label="主导航"><NavLink to="/app/world/life">生活应用</NavLink><NavLink to="/app/world/discipline">学科目录</NavLink><NavLink to="/app/search">搜索</NavLink><NavLink to="/app/my-trees">我的知识库</NavLink><NavLink to="/app/qualifications">我的资格</NavLink></nav>
  </>
}

function Layout({ children }: { children: ReactNode }) {
  return <><Header /><main className="shell">{children}</main><footer className="footer">{isMock ? 'PT2.0 W1 前端独立样机 · 内容均为合成演示，不能作为正式知识引用' : 'PT2.0 · 世界树'}</footer></>
}

function TaxonomyAside({ current }: { current: TaxonomyKind }) {
  return <aside className="aside"><div className="eyebrow">浏览视角</div><h2>一份知识，两种入口</h2><p>目录负责定位，概念保持同一个身份。</p><div className="aside-links"><NavLink className={current === 'life' ? 'selected' : ''} to="/app/world/life">生活应用 <span>→</span></NavLink><NavLink className={current === 'discipline' ? 'selected' : ''} to="/app/world/discipline">学科目录 <span>→</span></NavLink></div><div className="aside-note"><strong>试试汽车路径</strong><p>从出行用车进入汽车，再沿材料、冶炼和矿石追溯。</p></div></aside>
}

function readRestore(search: string): RestorePosition | null {
  const params = new URLSearchParams(search)
  const safePages = Number(params.get('r10_pages'))
  if (params.get('r10_notice') === 'position_unavailable' && Number.isInteger(safePages) && safePages >= 1 && safePages <= 6) {
    return { pages: safePages, id: '', scroll: 0, unavailable: true }
  }
  const pages = Number(params.get('r8_pages'))
  const scroll = Number(params.get('r8_scroll'))
  const id = params.get('r8_anchor') ?? ''
  if (!id || !Number.isInteger(pages) || pages < 1 || pages > 6 || !Number.isFinite(scroll) || scroll < 0) return null
  return { pages, id, scroll }
}
function positionPath(location: { pathname: string; search: string }, id: string, pages: number) {
  const next = new URLSearchParams(location.search)
  next.delete('r10_pages')
  next.delete('r10_notice')
  next.set('r8_anchor', id)
  next.set('r8_pages', String(Math.min(6, Math.max(1, pages))))
  next.set('r8_scroll', String(Math.max(0, Math.floor(window.scrollY))))
  return `${location.pathname}?${next}`
}
function markReturnPosition(location: { pathname: string; search: string }, id: string, pages: number) {
  const path = positionPath(location, id, pages)
  window.history.replaceState(window.history.state, '', path)
  return path
}

function WorldRecovery({ kind, deniedId, rootId, alternate, scenario, from }: {
  kind: TaxonomyKind; deniedId: string; rootId: string; alternate?: { kind: TaxonomyKind; root_category_id: string; title: string }
  scenario: Scenario; from: string | null
}) {
  const safeFrom = from?.startsWith(`/app/world/${kind}/`) ? safeReturnTarget(from) : null
  const match = safeFrom?.match(new RegExp(`^/app/world/${kind}/([^/?#]+)`))
  const parentId = match && match[1] !== deniedId ? decodeURIComponent(match[1]) : null
  const parent = useLoad(() => parentId ? api.category(parentId, scenario) : Promise.resolve(null), [parentId, scenario])
  const root = useLoad(() => rootId !== deniedId ? api.category(rootId, scenario) : Promise.resolve(null), [rootId, deniedId, scenario])
  const other = useLoad(() => alternate ? api.category(alternate.root_category_id, scenario) : Promise.resolve(null), [alternate?.root_category_id, scenario])
  const notice = useRef<HTMLDivElement>(null)
  const loading = parent.loading || root.loading || other.loading
  useEffect(() => { if (!loading) notice.current?.focus() }, [loading])
  useEffect(() => {
    const url = new URL(window.location.href)
    for (const key of ['from', 'r8_anchor', 'r8_pages', 'r8_scroll']) url.searchParams.delete(key)
    window.history.replaceState(window.history.state, '', url.pathname + url.search)
  }, [])
  if (loading) return <div className="state" role="status">正在核对最近可查看的目录…</div>
  const target = parent.data ? safeFrom : root.data ? `/app/world/${kind}` : other.data ? `/app/world/${alternate?.kind}` : null
  return <div className="state" role="alert" tabIndex={-1} ref={notice}><h2>无法查看此目录</h2><p>该内容不存在，或当前不可访问。原目录内容已清除。</p>{target ? <Link className="button primary" to={target}>返回最近可查看的目录</Link> : <Link className="button" to="/app/qualifications">查看账户状态</Link>}</div>
}

function WorldPage() {
  const { kind: kindParam, categoryId } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const kind: TaxonomyKind = kindParam === 'discipline' ? 'discipline' : 'life'
  const { scenario } = useScenario()
  const taxonomy = useLoad(() => api.taxonomies(scenario), [scenario])
  const rootId = taxonomy.data?.items.find((item) => item.kind === kind)?.root_category_id
  const activeId = categoryId ?? rootId
  const category = useLoad(() => activeId ? api.category(activeId, scenario) : Promise.resolve(null), [activeId, scenario])
  if (taxonomy.loading) return <div className="state" role="status">正在核对当前可查看目录入口…</div>
  if (taxonomy.error) return <ErrorView error={taxonomy.error} />
  if (!rootId) {
    const alternate = taxonomy.data?.items.find((item) => item.kind !== kind)
    return taxonomy.data?.items.length
      ? <div className="state" role="status"><h2>当前没有可查看的目录入口</h2><p>此视角暂时没有可查看目录。原目录内容已清除，请从有权入口重新浏览。</p>{alternate && <Link className="button" to={`/app/world/${alternate.kind}`}>前往可查看的{alternate.title}</Link>}</div>
      : <div className="state" role="status"><h2>暂时没有可浏览的目录</h2><p>当前未提供可浏览的目录。可稍后重试，或查看账户状态。</p><button className="button" onClick={() => window.location.reload()}>重新读取</button> <Link className="button" to="/app/qualifications">查看账户状态</Link></div>
  }
  if (category.loading) return <div className="state" role="status">正在核对当前目录及有权路径…</div>
  if (category.error) return category.error.status === 403 || category.error.status === 404
    ? <WorldRecovery kind={kind} deniedId={activeId ?? rootId} rootId={rootId} alternate={taxonomy.data?.items.find((item) => item.kind !== kind)} scenario={scenario} from={new URLSearchParams(location.search).get('from')} />
    : <ErrorView error={category.error} />
  if (!category.data || category.data.category_id !== activeId) return <div className="state" role="alert">当前目录无法确认，已清除旧路径。</div>
  if (activeId !== rootId && !category.data.ancestors.some((item) => item.id === rootId)) return <div className="state" role="alert">当前目录不属于此可查看入口。<Link to={`/app/world/${kind}`}>返回目录入口</Link></div>
  const currentTitle = category.data.title
  const trail = category.data.ancestors
  const pageKey = `${activeId}:${scenario}`
  const fromDirectory = new URLSearchParams(location.search).get('from')
  const safeDirectoryReturn = fromDirectory && fromDirectory.startsWith(`/app/world/${kind}`) ? safeReturnTarget(fromDirectory) : null
  const restore = readRestore(location.search)
  const childRestore = restore?.id.startsWith('category:') ? { ...restore, id: restore.id.slice(9) } : null
  const conceptRestore = restore?.id.startsWith('concept:') ? { ...restore, id: restore.id.slice(8) } : null
  return <div className="workspace"><TaxonomyAside current={kind} /><section className="content">
    {safeDirectoryReturn && safeDirectoryReturn !== location.pathname + location.search && <Link className="back" to={safeDirectoryReturn}>← 返回原目录位置</Link>}
    <div className="breadcrumbs"><Link to={`/app/world/${kind}`}>{kind === 'life' ? '生活应用' : '学科目录'}</Link>{trail.filter((item) => item.id !== rootId && item.id !== activeId).map((item) => <span key={item.id}> / <Link to={`/app/world/${kind}/${item.id}`}>{item.title}</Link></span>)}{activeId !== rootId && <span> / {currentTitle}</span>}</div>
    <div className="page-heading"><div><div className="eyebrow">WORLD TREE / {kind === 'life' ? 'LIFE' : 'DISCIPLINE'}</div><h1>{currentTitle}</h1><p>逐层查看目录，或打开概念沿知识关系继续探索。</p></div><div className="page-actions"><Link className="button" to={`/app/search?${new URLSearchParams({ kind, branch_id: activeId, return_to: location.pathname + location.search })}`}>在当前分支搜索</Link>{!isMock && <Link className="button" to={exportTarget(activeId, location.pathname + location.search)}>申请此目录结构导出</Link>}</div></div>
    <div className="taxonomy-summary">当前视角：{taxonomy.data?.items.find((item) => item.kind === kind)?.title ?? currentTitle} · 目录与知识关系分开呈现</div>
    <div className="section-title"><h2>下级目录</h2><span>按当前授权显示</span></div>
    <PagedSection<Category> pageKey={`children:${pageKey}`} restore={childRestore} load={(cursor) => api.children(activeId, scenario, cursor)} empty="当前目录没有可查看的下级目录。">{(items, pages) => <div className="card-grid">{items.map((item) => <Link className="folder-card" data-r8-id={item.category_id} key={item.category_id} onClick={(event) => { if (event.button || event.metaKey || event.ctrlKey) return; event.preventDefault(); const from = markReturnPosition(location, 'category:' + item.category_id, pages); navigate(`/app/world/${kind}/${item.category_id}?from=${encodeURIComponent(from)}`) }} to={`/app/world/${kind}/${item.category_id}`}><span className="folder-icon">▧</span><strong>{item.title}</strong><small>进入目录 <span aria-hidden="true">↗</span></small></Link>)}</div>}</PagedSection>
    <div className="section-title"><h2>收录概念</h2><span>同一概念可出现在多个目录位置</span></div>
    <PagedSection<Concept> pageKey={`concepts:${pageKey}`} restore={conceptRestore} load={(cursor) => api.categoryConcepts(activeId, scenario, cursor)} empty="当前目录没有可查看的概念。">{(items, pages) => <div className="concept-list">{items.map((concept) => <Link className="concept-card" data-r8-id={concept.concept_id} key={concept.concept_id} onClick={(event) => { if (event.button || event.metaKey || event.ctrlKey) return; event.preventDefault(); const from = markReturnPosition(location, 'concept:' + concept.concept_id, pages); navigate(`/app/concepts/${concept.concept_id}?view=${encodeURIComponent(activeId)}&from=${encodeURIComponent(from)}`) }} to={`/app/concepts/${concept.concept_id}`}><span className="concept-symbol">○</span><span><strong>{concept.title}</strong><small>{concept.visible_summary}</small></span><span className="arrow">↗</span></Link>)}</div>}</PagedSection>
  </section></div>
}

function ConceptPage() {
  const { conceptId = '' } = useParams()
  const { scenario } = useScenario()
  const [searchParams, setSearchParams] = useSearchParams()
  const requestedDirection = searchParams.get('direction')
  const direction: Direction = requestedDirection === 'in' || requestedDirection === 'out' ? requestedDirection : 'both'
  const location = useLocation()
  const identity = useReaderIdentity()
  const state = location.state as { from?: string; title?: string; kind?: TaxonomyKind; relationReturnKey?: string; relationReturnIntent?: 'target' | 'return' } | null
  const incomingKey = state?.relationReturnKey
  const returnKey = state?.relationReturnIntent === 'return' ? incomingKey : undefined
  const sourceAnchor = sourceRelation(returnKey, location.key, identity, conceptId)
  const restoreAnchor = relationAnchor(returnKey, location.key, identity, conceptId, direction)
  const [manualConceptKey, setManualConceptKey] = useState('')
  const manualConcept = manualConceptKey === location.key
  const concept = useLoad(() => {
    if (restoreAnchor && !manualConcept && !claimAutomaticRead(identity, false)) throw new RestoreBudgetError()
    return api.concept(conceptId, scenario)
  }, [conceptId, scenario, location.key, manualConcept])
  const conceptHeading = useRef<HTMLHeadingElement>(null)
  useEffect(() => { if (concept.data?.concept_id === conceptId) conceptHeading.current?.focus() }, [concept.data?.concept_id, conceptId])
  const positionReset = Boolean(incomingKey && !incomingRelation(incomingKey, identity))
  const parentKey = sourceAnchor?.parentKey ?? incomingKey
  const parentAnchor = incomingRelation(parentKey, identity)
  const returnState = parentAnchor ? { relationReturnKey: parentKey, relationReturnIntent: 'return' as const, from: parentAnchor.parentFrom } : undefined
  const from = safeReturnTarget(searchParams.get('from') ?? state?.from)
  const backTarget = (() => {
    if (!parentAnchor || !from.startsWith('/app/concepts/')) return from
    const target = new URL(from, window.location.origin)
    target.searchParams.set('from', parentAnchor.parentFrom)
    return safeReturnTarget(target.pathname + target.search)
  })()
  const view = searchParams.get('view')
  const activePlacement = concept.data?.placements.find((item) => item.category_id === view)
  if (concept.loading) return <div className="state" role="status">正在读取当前可查看内容…</div>
  if (concept.budget) return <AutomaticBudgetView onManual={() => setManualConceptKey(location.key)} />
  if (concept.error) return <><ErrorView error={concept.error} />{from !== '/app/world/life' && <p className="concept-safe-return"><Link className="button" to={backTarget} state={returnState}>返回原路径</Link></p>}</>
  if (!concept.data) return <div className="state">暂时无法读取，请重试。</div>
  const data = concept.data
  return <div className="detail-layout"><div className="detail-main"><Link className="back" to={backTarget} state={returnState}>← {from.startsWith('/app/my-trees/') ? '返回我的知识库' : '返回原路径'}</Link>
    <div className="eyebrow">概念 · {data.policy_label} · 修订 {data.revision_id}</div><h1 className="detail-title" ref={conceptHeading} tabIndex={-1}>{data.title}</h1>{positionReset && <p className="state" role="status">本次探索位置已重置，可从当前可查看内容继续。</p>}<p className="lead">{data.visible_summary}</p>{data.body_segments.map((segment, index) => <p key={index}>{segment.text}</p>)}
    {data.capabilities.includes('reference') && <div className="concept-tree-entry"><Link className="button" to={`/app/my-trees?${new URLSearchParams({ link_concept: data.concept_id })}`}>新建个人树并关联此概念</Link><p>建树后需在节点上确认关联并保存；保存时服务端仍会核对当前权限。</p></div>}
    {activePlacement && <div className="taxonomy-summary">当前视角：{activePlacement.kind === 'life' ? '生活应用' : '学科目录'} › {activePlacement.category_title}　<Link to={`/app/world/${activePlacement.kind}/${activePlacement.category_id}`}>进入此目录 ↗</Link></div>}
    <div className="section-title"><h2>目录位置</h2><span>同一概念 ID：{data.concept_id}</span></div><div className="placement-list">{data.placements.length ? data.placements.map((placement) => { const next = new URLSearchParams(searchParams); next.set('view', placement.category_id); next.set('from', from); return <Link className={`placement ${view === placement.category_id ? 'active' : ''}`} key={placement.category_id} to={`?${next}`} state={state}><span>{placement.kind === 'life' ? '生活应用' : '学科目录'}</span><strong>{placement.category_title}</strong><span>{view === placement.category_id ? '当前视角' : '切换视角 ↗'}</span></Link> }) : <div className="empty">当前没有可查看的目录位置。</div>}</div>{!isMock && data.placements.length > 0 && <div className="concept-export"><h2>按可见目录申请结构导出</h2><p>选择一处当前可见收录位置作为导出分支；生成时仍由服务端核对导出许可。</p><div className="export-placement-links">{data.placements.map((placement) => <Link className="button" key={placement.category_id} to={exportTarget(placement.category_id, location.pathname + location.search)}>{placement.kind === 'life' ? '生活应用' : '学科目录'} · {placement.category_title}</Link>)}</div></div>}<div className="source">{data.sources.length ? `依据：${data.sources.map((source) => source.label).join('、')}` : '当前没有可查看的依据'}{isMock && '。此样本仅供界面联调。'}</div>
  </div><RelationsPanel conceptId={conceptId} direction={direction} view={activePlacement?.category_id} searchParams={searchParams} setSearchParams={setSearchParams} restoreAnchor={manualConcept ? null : restoreAnchor} parentKey={parentKey} parentFrom={from} /></div>
}

function RelationsPanel({ conceptId, direction, view, searchParams, setSearchParams, restoreAnchor, parentKey, parentFrom }: { conceptId: string; direction: Direction; view?: string; searchParams: URLSearchParams; setSearchParams: ReturnType<typeof useSearchParams>[1]; restoreAnchor: RelationAnchor | null; parentKey?: string; parentFrom: string }) {
  const { scenario } = useScenario()
  const location = useLocation()
  const navigate = useNavigate()
  const identity = useReaderIdentity()
  const returnParams = new URLSearchParams()
  if (view) returnParams.set('view', view)
  if (direction !== 'both') returnParams.set('direction', direction)
  const returnTo = safeReturnTarget(`${location.pathname}${returnParams.size ? `?${returnParams}` : ''}`)
  const scopeKey = JSON.stringify([conceptId, direction, scenario])
  const [openedKey, setOpenedKey] = useState<string | null>(() => restoreAnchor ? scopeKey : null)
  useEffect(() => { if (restoreAnchor) setOpenedKey(scopeKey) }, [restoreAnchor?.key, scopeKey])
  const opened = openedKey === scopeKey
  const restore: RestorePosition | null = restoreAnchor ? { pages: Math.min(3, restoreAnchor.pages), id: `${restoreAnchor.relationId}:${restoreAnchor.relationDirection}:${restoreAnchor.targetConceptId}`, scroll: restoreAnchor.scroll } : null
  async function readRelations(cursor?: string, automatic = false) {
    if (automatic && !claimAutomaticRead(identity)) throw new RestoreBudgetError()
    const page = await api.relations(conceptId, direction, scenario, cursor)
    if (automatic && !recordAutomaticRelations(page.items.length)) throw new RestoreBudgetError()
    return page
  }
  return <aside className="relation-panel"><div className="eyebrow">KNOWLEDGE LINKS</div><h2>知识关系</h2><p>关系与目录收录位置分开。选择方向后，主动读取当前概念的一跳可见关系；不会自动展开下一层。</p><div className="segmented" role="group" aria-label="关系方向">{([['both', '全部'], ['out', '向外'], ['in', '向内']] as const).map(([value, label]) => <button key={value} type="button" className={direction === value ? 'active' : ''} aria-pressed={direction === value} onClick={() => { const next = new URLSearchParams(searchParams); next.set('direction', value); setSearchParams(next, { state: { ...(location.state ?? {}), relationReturnKey: parentKey, relationReturnIntent: 'target' } }) }}>{label}</button>)}</div>
    <button className="button" type="button" aria-expanded={opened} aria-controls="relation-one-hop" onClick={() => setOpenedKey(opened ? null : scopeKey)}>{opened ? '收起这一跳关系' : '查看这一跳关系'}</button>
    {opened && <div id="relation-one-hop"><PagedSection<Relation> pageKey={`relations:${scopeKey}`} focusAfterRetry restore={restore} restoreMode="memory" restoreMaxPages={3} restoreKey={(relation) => `${relation.relation_id}:${relation.direction}:${relation.target.concept_id}`} load={readRelations} empty="当前方向没有已发布且可查看的关系。受限路径不会显示中间节点或数量。">{(items, pages) => <div className="relations">{items.map((relation) => { const target = `/app/concepts/${encodeURIComponent(relation.target.concept_id)}?from=${encodeURIComponent(returnTo)}`; return <Link className="relation-card" data-r8-id={`${relation.relation_id}:${relation.direction}:${relation.target.concept_id}`} key={`${relation.relation_id}-${relation.direction}`} to={target} onClick={(event) => { if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return; event.preventDefault(); const key = rememberRelation({ sourceLocationKey: location.key, sourceConceptId: conceptId, direction, relationId: relation.relation_id, relationDirection: relation.direction, targetConceptId: relation.target.concept_id, parentFrom, pages: Math.min(3, pages), scroll: Math.max(0, Math.floor(window.scrollY)), identity, parentKey }); navigate(target, { state: { from: returnTo, relationReturnKey: key, relationReturnIntent: 'target' } }) }}><span className="relation-direction">{relation.direction === 'out' ? '→ 向外' : '← 向内'}</span><strong>{relation.label} · {relation.target.title}</strong><small>{relation.scope || '适用范围待核'}</small><small>依据：{relation.evidence || '当前无可展示的依据标签'}</small></Link> })}</div>}</PagedSection></div>}
  </aside>
}

function filterName(kind: 'type' | 'relation_type', code: string | null) {
  if (!code) return kind === 'type' ? '全部类型' : '全部关系'
  if (kind === 'type') return conceptTypes.types.find((item) => item.code === code)?.label ?? '知识类型暂无中文名称'
  return relationTypes.types.find((item) => item.code === code)?.forward_label ?? '关系类型暂无中文名称'
}

function SearchPage() {
  const { scenario } = useScenario()
  const location = useLocation()
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const [draft, setDraft] = useState(params.get('q') ?? '')
  const [filterOpen, setFilterOpen] = useState(false)
  const [pending, setPending] = useState(() => new URLSearchParams(params))
  const filterButton = useRef<HTMLButtonElement>(null)
  const queryText = params.get('q') ?? ''
  useEffect(() => setDraft(queryText), [queryText])
  useEffect(() => setPending(new URLSearchParams(params)), [params.toString()])
  const query = params.toString()
  const directoryReturn = params.has('return_to') ? safeReturnTarget(params.get('return_to')) : null
  const hasQuery = Boolean(params.get('q')?.trim())
  const searchPage = (cursor?: string) => { const next = new URLSearchParams(params); if (cursor) next.set('cursor', cursor); else next.delete('cursor'); return api.search(next, scenario) }
  const selectedType = pending.get('type') ?? ''
  const selectedRelationType = pending.get('relation_type') ?? ''
  const branchId = params.get('branch_id')
  const availableBranch = branchId ?? params.get('branch_context')
  const branch = useLoad(() => availableBranch ? api.category(availableBranch, scenario) : Promise.resolve(null), [availableBranch, scenario])
  function submit(event: FormEvent) { event.preventDefault(); const next = new URLSearchParams(params); next.set('q', draft); for (const key of ['r8_anchor', 'r8_pages', 'r8_scroll', 'r10_pages', 'r10_notice']) next.delete(key); setParams(next) }
  function changeFilter(key: string, value: string) {
    const next = new URLSearchParams(pending)
    if (value) next.set(key, value)
    else next.delete(key)
    if (key === 'branch_id') {
      if (!value && availableBranch) next.set('branch_context', availableBranch)
      if (value) next.delete('branch_context')
    }
    setPending(next)
  }
  function applyFilters() {
    const next = new URLSearchParams(params)
    for (const key of ['kind', 'branch_id', 'branch_context', 'type', 'relation_type']) {
      const value = pending.get(key)
      if (value) next.set(key, value)
      else next.delete(key)
    }
    for (const key of ['r8_anchor', 'r8_pages', 'r8_scroll', 'r10_pages', 'r10_notice']) next.delete(key)
    setParams(next)
    setFilterOpen(false)
    filterButton.current?.focus()
  }
  function closeFilters() {
    setPending(new URLSearchParams(params))
    setFilterOpen(false)
    filterButton.current?.focus()
  }
  const restore = readRestore(location.search)
  return <div className="search-page"><div className="eyebrow">EXPLORE / SEARCH</div><h1>搜索世界树</h1>{directoryReturn && <Link className="back" to={directoryReturn}>← 返回原目录</Link>}<p>结果按概念去重，仅显示当前可查看的内容与命中位置。</p>
  <form className="search-form" onSubmit={submit}><label className="sr-only" htmlFor="query">搜索词</label><input id="query" value={draft} onChange={(event) => setDraft(event.target.value)} placeholder="输入中文关键词" /><button type="submit">搜索</button></form>
  <div className="filter-toolbar"><button ref={filterButton} className="button filter-toggle" aria-controls="search-filter-panel" aria-expanded={filterOpen} onClick={() => setFilterOpen((value) => !value)}>筛选条件 {filterOpen ? '收起' : '展开'}</button><span>已应用：{params.get('kind') === 'life' ? '生活应用' : params.get('kind') === 'discipline' ? '学科目录' : '全部视角'} · {branchId ? '当前分支' : '全部范围'} · {filterName('type', params.get('type'))} · {filterName('relation_type', params.get('relation_type'))}</span></div>
  <div id="search-filter-panel" className={`filter-panel ${filterOpen ? 'open' : ''}`}><div className="filters">
    <label>目录视角 <select value={pending.get('kind') ?? ''} onChange={(e) => changeFilter('kind', e.target.value)}><option value="">全部</option><option value="life">生活应用</option><option value="discipline">学科目录</option></select></label>
    <label>搜索范围 <select value={pending.get('branch_id') ? 'branch' : 'all'} onChange={(e) => changeFilter('branch_id', e.target.value === 'branch' ? availableBranch ?? '' : '')}><option value="all">全部可见目录</option>{availableBranch && <option value="branch">当前分支</option>}</select></label></div>
    <div className="type-filters"><label>知识类型 <select value={selectedType} onChange={(e) => changeFilter('type', e.target.value)}><option value="">全部类型</option>{selectedType && !conceptTypes.types.some((x) => x.code === selectedType) && <option value={selectedType}>知识类型暂无中文名称</option>}{conceptTypes.types.map((x) => <option key={x.code} value={x.code}>{x.label}</option>)}</select></label>
    <label>关系类型 <select value={selectedRelationType} onChange={(e) => changeFilter('relation_type', e.target.value)}><option value="">全部关系</option>{selectedRelationType && !relationTypes.types.some((x) => x.code === selectedRelationType) && <option value={selectedRelationType}>关系类型暂无中文名称</option>}{relationTypes.types.map((x) => <option key={x.code} value={x.code}>{x.forward_label}</option>)}</select></label></div>
    <div className="filter-actions"><button className="button primary" onClick={applyFilters}>应用筛选</button><button className="button" onClick={closeFilters}>关闭</button><button className="text-button" onClick={() => { setDraft(''); setFilterOpen(false); setParams(directoryReturn ? { return_to: directoryReturn } : {}) }}>清除条件</button></div></div>
  {branchId && <div className="filter-chips">当前分支：{branch.data?.title ?? '当前分支不可查看'}</div>}
  {(params.get('type') && filterName('type', params.get('type')).includes('暂无中文名称') || params.get('relation_type') && filterName('relation_type', params.get('relation_type')).includes('暂无中文名称')) && <p className="filter-warning" role="status">当前条件有尚未命名的筛选值；如无结果，可清除条件重试。</p>}
  <p className="filter-pending">类型与关系名称来自 v1 候选词表；结果按当前授权重新读取。</p>
  {hasQuery ? <PagedSection<Concept & { matched_paths: string[] }> pageKey={`search:${query}:${scenario}`} restore={restore} onInvalid={() => setParams(queryText ? { q: queryText } : {})} load={searchPage} empty="当前条件下没有可查看结果。">{(items, pages) => <div className="concept-list">{items.map((item) => <Link className="concept-card" data-r8-id={item.concept_id} key={item.concept_id} to={`/app/concepts/${item.concept_id}`} onClick={(e) => { if (e.button || e.metaKey || e.ctrlKey) return; e.preventDefault(); const from = markReturnPosition(location, item.concept_id, pages); navigate(`/app/concepts/${item.concept_id}?from=${encodeURIComponent(from)}`) }}><span className="concept-symbol">○</span><span><strong>{item.title}</strong><small>{item.visible_summary}</small><em>命中位置：{item.matched_paths.join('、') || '关系路径'}</em></span><span className="arrow">↗</span></Link>)}</div>}</PagedSection> : <div className="empty">输入关键词，开始搜索世界树。</div>}</div>
}

function QualificationsPage() {
  const { scenario } = useScenario()
  const navigate = useNavigate()
  const [logoutError, setLogoutError] = useState('')
  const me = useLoad(() => api.me(scenario), [scenario])
  return <div className="simple-page"><div className="eyebrow">ACCOUNT / ACCESS</div><h1>我的等级和领域资格</h1><StateView state={me}>{(data) => <div className="info-card"><p>阅读等级 <strong>{data.account.read_level}</strong></p><p>领域资格 <strong>{data.account.domain_qualifications.length ? data.account.domain_qualifications.join('、') : '当前无有效领域资格'}</strong></p><p>资格申请与续期流程待 BE 真实接口及 UX 页面稿接入。</p>{!isMock && data.account.capabilities.some((item) => ['kb_candidate_edit', 'professional_review', 'admin_review'].includes(item)) && <p><Link className="button" to="/app/ops/kb/packages">查看候选包审核</Link></p>}{!isMock && <button className="button" onClick={async () => { try { await logout(); clearRelationAnchors(); navigate('/login', { replace: true }) } catch (error) { setLogoutError(error instanceof ApiError ? error.message : '注销失败，请重试') } }}>退出登录</button>}{logoutError && <p role="alert">{logoutError}</p>}</div>}</StateView></div>
}

function LoginPage() {
  const { scenario, setScenario } = useScenario()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const returnTo = safeReturnTarget(params.get('return_to'))
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  async function submit(event: FormEvent) {
    event.preventDefault()
    setPending(true); setError('')
    try { await login(email, password); clearRelationAnchors(); setPassword(''); navigate(returnTo, { replace: true }) }
    catch (failure) { setError(failure instanceof ApiError ? failure.message : '登录失败，请重试') }
    finally { setPending(false) }
  }
  if (!isMock) return <div className="simple-page"><div className="eyebrow">ACCOUNT</div><h1>登录后浏览世界树</h1><p>登录后将重新检查目标内容的当前访问权限。</p><form className="login-form" onSubmit={submit}><label>邮箱<input type="email" autoComplete="username" required value={email} onChange={(event) => setEmail(event.target.value)} /></label><label>密码<input type="password" autoComplete="current-password" required value={password} onChange={(event) => setPassword(event.target.value)} /></label>{error && <p role="alert">{error}</p>}<button className="button primary" disabled={pending}>{pending ? '正在登录…' : '登录'}</button></form></div>
  return <div className="simple-page"><div className="eyebrow">DEMO LOGIN</div><h1>登录后浏览世界树</h1><p>本地合成身份选择只用于联调，不连接真实账户。</p><div className="info-card"><p>当前：{scenario === 'anonymous' ? '未登录' : scenario === 'l3' ? 'L3 材料领域' : 'L1 通识'}</p><button className="button primary" onClick={() => { setScenario('l1'); navigate(returnTo, { replace: true }) }}>使用 L1 演示身份</button> <button className="button" onClick={() => { setScenario('l3'); navigate(returnTo, { replace: true }) }}>使用 L3 演示身份</button></div></div>
}

export default function App() {
  const location = useLocation()
  const navigationFocus = useMemo(() => document.activeElement, [location.key])
  return <NavigationFocusContext.Provider value={navigationFocus}><Layout><Routes><Route path="/" element={<Navigate to="/app/world/life" replace />} /><Route path="/login" element={<LoginPage />} />{sessionPreviewEnabled && <Route path="/session-preview" element={<SessionPreview />} />}<Route path="/app" element={<Navigate to="/app/world/life" replace />} /><Route path="/app/world/:kind/:categoryId?" element={<Protected><WorldPage /></Protected>} /><Route path="/app/concepts/:conceptId" element={<Protected><ConceptPage /></Protected>} /><Route path="/app/search" element={<Protected><SearchPage /></Protected>} /><Route path="/app/my-trees" element={<Protected><PersonalTreeList /></Protected>} /><Route path="/app/my-trees/:treeId/share" element={<Protected><AuthorSharePage /></Protected>} /><Route path="/app/my-trees/:treeId" element={<Protected><PersonalTreeEditor /></Protected>} /><Route path="/app/share-receive-code" element={<Protected><ReceiveCodePage /></Protected>} /><Route path="/app/shared/:shareId" element={<Protected><SharedSnapshotPage /></Protected>} /><Route path="/app/exports" element={<Protected><ExportPage /></Protected>} /><Route path="/app/qualifications" element={<Protected><QualificationsPage /></Protected>} /><Route path="/app/ops/kb/packages" element={<Protected><PackageListPage /></Protected>} /><Route path="/app/ops/kb/packages/:packageId" element={<Protected><PackageDetailPage /></Protected>} /><Route path="*" element={<div className="state">页面不存在。<Link to="/app/world/life">返回世界树</Link></div>} /></Routes></Layout></NavigationFocusContext.Provider>
}
