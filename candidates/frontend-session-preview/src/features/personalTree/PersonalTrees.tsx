import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useBlocker, useNavigate, useParams, useSearchParams } from 'react-router'
import { ApiError, api, get } from '../../api/client'
import { isMock } from '../../api/mode'
import type { Concept, Scenario } from '../../api/types'
import { useScenario } from '../account/ScenarioContext'
import { personalTrees, treeErrorMessage, type TreeSummary } from './transport'
import { childNodes, isDescendant, type PersonalTree, type TreeNode } from './model'
import { TreeHistory } from './TreeHistory'
import { localTimeLabel } from '../share/timeLabel'

export function PersonalTreeList() {
  const { scenario } = useScenario()
  const navigate = useNavigate()
  const [routeParams] = useSearchParams()
  const linkConceptId = routeParams.get('link_concept')
  const [trees, setTrees] = useState<TreeSummary[]>([])
  const [listState, setListState] = useState<'loading' | 'ready' | 'error'>('loading')
  const [attempt, setAttempt] = useState(0)
  const [title, setTitle] = useState('')
  const [error, setError] = useState('')
  const [createKey, setCreateKey] = useState<string | null>(null)
  useEffect(() => {
    let active = true
    setTrees([])
    setListState('loading')
    personalTrees.list(scenario).then(items => {
      if (active) { setTrees(items); setListState('ready') }
    }).catch(() => { if (active) setListState('error') })
    return () => { active = false }
  }, [scenario, attempt])
  async function create(event: FormEvent) {
    event.preventDefault(); setError('')
    const key = createKey ?? crypto.randomUUID()
    setCreateKey(key)
    try {
      const tree = await personalTrees.create(title, scenario, key)
      const linkIntent = linkConceptId ? `?${new URLSearchParams({ node: tree.root_id, link_concept: linkConceptId })}` : ''
      navigate(`/app/my-trees/${encodeURIComponent(tree.tree_id)}${linkIntent}`)
    }
    catch (failure) { setError(treeErrorMessage(failure)) }
  }
  return <div className="simple-page personal-tree"><div className="eyebrow">MY KNOWLEDGE / {isMock ? 'SYNTHETIC' : 'PRIVATE'}</div><h1>我的知识库</h1><p>{isMock ? '合成个人树样机。数据只保存在当前浏览器的演示命名空间，不代表服务端保存或真实授权。' : '打开已保存的个人树，或创建一棵新树。'}</p>{linkConceptId && <p className="export-boundary">已从公共概念进入。新建树后请在根节点确认关联并保存；概念身份与权限会重新核对。</p>}<p><Link className="button" to="/app/share-receive-code">生成分享领取码</Link></p><form className="tree-create" onSubmit={create}><label>新树名称 <input value={title} onChange={(event) => { setTitle(event.target.value); setCreateKey(null) }} required maxLength={80} placeholder="例如：我的汽车知识" /></label><button className="button primary">新建树</button></form>{error && <p role="alert">{error}</p>}<div className="section-title"><h2>我的树</h2><span>{listState === 'ready' && `${trees.length} 棵`}</span></div>{listState === 'loading' ? <p role="status">正在读取我的树…</p> : listState === 'error' ? <div role="alert">未能读取个人树列表。<button onClick={() => setAttempt(value => value + 1)}>重新读取</button></div> : trees.length ? <div className="ops-list">{trees.map((tree) => <Link className="ops-card" key={tree.tree_id} to={`/app/my-trees/${tree.tree_id}`}><strong>{tree.title}</strong><small>修订 {tree.revision} · 打开编辑</small></Link>)}</div> : <div className="empty">当前账号还没有个人树。新建后可在这里重开。</div>}</div>
}

function PublicReference({ id, scenario, returnTo }: { id: string; scenario: Scenario; returnTo: string }) {
  const [concept, setConcept] = useState<Concept | null>(null)
  const [loadedKey, setLoadedKey] = useState('')
  const key = `${id}:${scenario}`
  useEffect(() => {
    let active = true
    setConcept(null); setLoadedKey('')
    api.concept(id, scenario).then((value) => { if (active) { setConcept(value); setLoadedKey(key) } }).catch(() => { if (active) { setConcept(null); setLoadedKey(key) } })
    return () => { active = false }
  }, [id, scenario, key])
  if (loadedKey !== key) return <span>正在核对公共知识关联…</span>
  if (!concept) return <span>关联的公共知识当前不可查看</span>
  return <Link to={`/app/concepts/${encodeURIComponent(id)}?from=${encodeURIComponent(returnTo)}`}>{concept.title}</Link>
}

export function PersonalTreeEditor() {
  const { treeId = '' } = useParams()
  const { scenario } = useScenario()
  const [routeParams, setRouteParams] = useSearchParams()
  const requestedNode = routeParams.get('node')
  const requestedLink = routeParams.get('link_concept')
  const requestedView = routeParams.get('view') === 'canvas' ? 'canvas' : 'outline'
  const pendingNodeFocus = useRef('')
  const [draft, setDraft] = useState<PersonalTree | null>(null)
  const [savedTree, setSavedTree] = useState<PersonalTree | null>(null)
  const [baseRevision, setBaseRevision] = useState(0)
  const [selectedId, setSelectedId] = useState('')
  const [dirty, setDirty] = useState(false)
  const blocker = useBlocker(({ currentLocation, nextLocation }) => dirty && currentLocation.pathname !== nextLocation.pathname)
  const lastEditorFocus = useRef<HTMLElement | null>(null)
  const stayButton = useRef<HTMLButtonElement>(null)
  useEffect(() => { if (blocker.state === 'blocked') stayButton.current?.focus() }, [blocker.state])
  const [status, setStatus] = useState('正在读取…')
  const [view, setView] = useState<'outline' | 'canvas'>('outline')
  const [query, setQuery] = useState('')
  const [matches, setMatches] = useState<Concept[]>([])
  const [pendingConcept, setPendingConcept] = useState<Concept | null>(null)
  const [pendingConceptStatus, setPendingConceptStatus] = useState('')
  const [searching, setSearching] = useState(false)
  const [saveKey, setSaveKey] = useState<string | null>(null)
  const [copyOrigin, setCopyOrigin] = useState('')
  useEffect(() => {
    setCopyOrigin('')
    if (isMock || import.meta.env.VITE_SHARE_TERM_R12 !== 'enabled' || !treeId) return
    let active = true
    get<{ origin_kind: string; copied_at: string }>(`/api/v1/personal-trees/${encodeURIComponent(treeId)}/copy-origin`, scenario)
      .then((value) => { if (active && value.origin_kind === 'shared_snapshot') setCopyOrigin(`此树由共享快照复制，复制于 ${localTimeLabel(value.copied_at)}。它是你的独立副本，出处不授予原树访问权限。`) })
      .catch(() => { if (active) setCopyOrigin('') })
    return () => { active = false }
  }, [treeId, scenario])
  useEffect(() => {
    if (!requestedLink) { setPendingConcept(null); setPendingConceptStatus(''); return }
    let active = true
    setPendingConcept(null); setPendingConceptStatus('正在重新核对公共概念权限…')
    api.concept(requestedLink, scenario).then((concept) => {
      if (!active) return
      if (concept.capabilities.includes('reference')) { setPendingConcept(concept); setPendingConceptStatus('') }
      else setPendingConceptStatus('此公共概念当前不可引用。原树内容不受影响。')
    }).catch(() => { if (active) setPendingConceptStatus('此公共概念当前不可查看或引用。原树内容不受影响。') })
    return () => { active = false }
  }, [requestedLink, scenario])
  useEffect(() => {
    let active = true
    setDraft(null); setSavedTree(null); setMatches([]); setSelectedId(''); setStatus('正在读取…')
    personalTrees.get(treeId, scenario).then((tree) => {
      if (!active) return
      const validNode = requestedNode && tree.nodes.some((node) => node.id === requestedNode) ? requestedNode : tree.root_id
      setDraft(tree); setSavedTree(tree); setBaseRevision(tree.revision); setSelectedId(validNode); setView(requestedView); setDirty(false)
      setStatus(requestedNode && validNode !== requestedNode ? '原节点当前不可查看，已定位到此树的有权根节点。' : `已打开修订 ${tree.revision}`)
      pendingNodeFocus.current = validNode
      if (requestedNode && validNode !== requestedNode) setRouteParams((params) => { const next = new URLSearchParams(params); next.set('node', validNode); return next }, { replace: true })
    }).catch(() => { if (active) { setDraft(null); setStatus('无法查看此树：对象不存在，或当前不可访问') } })
    return () => { active = false }
  }, [treeId, scenario])
  useEffect(() => {
    if (!draft || pendingNodeFocus.current !== selectedId) return
    const frame = requestAnimationFrame(() => {
      const target = Array.from(document.querySelectorAll<HTMLButtonElement>('[data-tree-node]')).find((button) => button.dataset.treeNode === selectedId)
      target?.focus()
      pendingNodeFocus.current = ''
    })
    return () => cancelAnimationFrame(frame)
  }, [draft, selectedId, view])
  useEffect(() => {
    if (!dirty) return
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])
  if (!draft || draft.tree_id !== treeId) return <div className="state" role="status">{status} <Link to="/app/my-trees">返回我的知识库</Link></div>
  const tree = draft
  const selected = draft.nodes.find((node) => node.id === selectedId) ?? draft.nodes[0]
  const returnTo = `/app/my-trees/${encodeURIComponent(treeId)}?${new URLSearchParams({ node: selected.id, view })}`
  function chooseNode(id: string) {
    setSelectedId(id)
    setRouteParams((params) => { const next = new URLSearchParams(params); next.set('node', id); next.set('view', view); return next }, { replace: true })
  }
  const mutate = (update: (tree: PersonalTree) => PersonalTree) => { setDraft((current) => current ? update(current) : current); setDirty(true); setSaveKey(null); setStatus('未保存的本地改动') }
  const updateNode = (id: string, changes: Partial<TreeNode>) => mutate((tree) => ({ ...tree, nodes: tree.nodes.map((node) => node.id === id ? { ...node, ...changes } : node) }))
  function addChild() {
    const id = crypto.randomUUID()
    mutate((tree) => ({ ...tree, nodes: [...tree.nodes, { id, parent_id: selected.id, title: '新节点', note: '', concept_id: null, x: 0, y: 0 }] }))
    chooseNode(id)
  }
  async function search(event: FormEvent) {
    event.preventDefault(); setSearching(true); setMatches([])
    try { const result = await api.search(new URLSearchParams({ q: query }), scenario); setMatches(result.items) }
    catch { setStatus('公共概念搜索失败；原树未改变') }
    finally { setSearching(false) }
  }
  async function link(concept: Concept) {
    try {
      const visible = await api.concept(concept.concept_id, scenario)
      if (!visible.capabilities.includes('reference')) throw new Error('不可引用')
      updateNode(selected.id, { concept_id: visible.concept_id, reference_unavailable: false }); setMatches([])
      if (requestedLink === visible.concept_id) {
        setPendingConcept(null); setStatus('已关联到当前节点，仍需保存个人树。')
        setRouteParams((params) => { const next = new URLSearchParams(params); next.delete('link_concept'); return next }, { replace: true })
      }
    }
    catch { setStatus('该公共概念当前不可查看，关联未保存') }
  }
  async function save(): Promise<boolean> {
    if (!draft || !dirty) return false
    const key = saveKey ?? crypto.randomUUID()
    setSaveKey(key); setStatus(isMock ? '正在保存合成树…' : '正在保存个人树…')
    try { const saved = await personalTrees.save(draft, baseRevision, scenario, key); setDraft(saved); setSavedTree(saved); setBaseRevision(saved.revision); setDirty(false); setSaveKey(null); setStatus(`已保存${isMock ? '合成' : ''}修订 ${saved.revision}；可刷新重开`); return true }
    catch (failure) { setStatus(failure instanceof ApiError && failure.status === 409 ? '版本冲突：本地改动已保留，请重新读取并比较后处理' : failure instanceof Error ? `保存失败：${treeErrorMessage(failure)}；本地改动已保留` : '保存失败；本地改动已保留'); return false }
  }
  function reopen() {
    if (dirty && !window.confirm('本地有未保存改动。确定丢弃并重新读取已保存的修订吗？')) return
    personalTrees.get(treeId, scenario).then((tree) => { setDraft(tree); setSavedTree(tree); setBaseRevision(tree.revision); setSelectedId(tree.root_id); setDirty(false); setSaveKey(null); setStatus(`已重新打开修订 ${tree.revision}`) }).catch(() => setStatus('重读失败，当前改动仍保留'))
  }
  function stayOnTree() {
    if (blocker.state !== 'blocked') return
    blocker.reset()
    requestAnimationFrame(() => {
      if (lastEditorFocus.current?.isConnected) lastEditorFocus.current.focus()
      else document.querySelector<HTMLButtonElement>('[data-tree-node].active')?.focus()
    })
  }
  async function saveAndLeave() {
    if (blocker.state !== 'blocked') return
    const pending = blocker
    if (await save()) pending.proceed()
  }
  function outline(node: TreeNode, depth = 0): React.ReactNode {
    return <li key={node.id}><button data-tree-node={node.id} className={selectedId === node.id ? 'active' : ''} onClick={() => chooseNode(node.id)} style={{ paddingInlineStart: `${12 + depth * 18}px` }}>{node.title}{node.reference_unavailable ? ' · 公共引用当前不可查看' : node.concept_id && ' · 公共引用'}</button>{childNodes(tree, node.id).length > 0 && <ul>{childNodes(tree, node.id).map((child) => outline(child, depth + 1))}</ul>}</li>
  }
  return <div className="simple-page personal-tree" onFocusCapture={(event) => { const target = event.target as HTMLElement; if (target.matches(".tree-editor input,.tree-editor textarea,[data-tree-node]")) lastEditorFocus.current = target }}>{blocker.state === "blocked" && <div className="tree-leave-backdrop"><section className="tree-leave-dialog" role="alertdialog" aria-modal="true" aria-labelledby="tree-leave-title"><h2 id="tree-leave-title">这棵树有未保存改动</h2><p>选择保存后离开、明确放弃改动，或返回原节点继续编辑。</p><p role="status">{status}</p><div className="tree-leave-actions"><button ref={stayButton} className="button" type="button" onClick={stayOnTree}>继续编辑</button><button className="button" type="button" onClick={() => void saveAndLeave()}>保存后离开</button><button className="button primary" type="button" onClick={() => blocker.proceed()}>放弃改动并离开</button></div></section></div>}<Link className="back" to="/app/my-trees">← 我的知识库</Link><div className="eyebrow">PERSONAL TREE / {isMock ? 'SYNTHETIC' : 'PRIVATE'}</div><h1>{draft.title}</h1><p>大纲与画布读取同一结构；画布坐标只影响布局。公共引用保存稳定概念 ID，私有备注不写回公共世界树。</p>{copyOrigin && <p className="export-boundary">{copyOrigin}</p>}<div className="tree-toolbar"><span role="status" aria-live="polite">{status}</span><button className="button" onClick={reopen}>重开已保存版</button><button className="button primary" disabled={!dirty} onClick={save}>保存修订</button><Link className="button" to={`/app/my-trees/${encodeURIComponent(treeId)}/share`} >分享已保存版</Link></div><TreeHistory tree={savedTree ?? draft} baseRevision={baseRevision} dirty={dirty} scenario={scenario} onRestored={(restored) => { setDraft(restored); setSavedTree(restored); setBaseRevision(restored.revision); setSelectedId(restored.root_id); setRouteParams((params) => { const next = new URLSearchParams(params); next.set('node', restored.root_id); return next }, { replace: true }); pendingNodeFocus.current = restored.root_id; setDirty(false); setSaveKey(null); setStatus(`已恢复${isMock ? '合成' : ''}修订 ${restored.revision}`) }} /><div className="segmented tree-view-tabs" role="group" aria-label="编辑视图"><button className={view === 'outline' ? 'active' : ''} onClick={() => { setView('outline'); setRouteParams((params) => { const next = new URLSearchParams(params); next.set('node', selected.id); next.set('view', 'outline'); return next }, { replace: true }) }}>大纲</button><button className={view === 'canvas' ? 'active' : ''} onClick={() => { setView('canvas'); setRouteParams((params) => { const next = new URLSearchParams(params); next.set('node', selected.id); next.set('view', 'canvas'); return next }, { replace: true }) }}>画布</button></div><div className="tree-editor"><section className="tree-structure" aria-label={view === 'outline' ? '个人树大纲' : '个人树画布'}>{view === 'outline' ? <ul className="tree-outline">{outline(draft.nodes.find((node) => node.id === draft.root_id)!)}</ul> : <div className="tree-canvas">{draft.nodes.map((node) => <button data-tree-node={node.id} key={node.id} className={selectedId === node.id ? 'active' : ''} onClick={() => chooseNode(node.id)}><small>{node.parent_id ? '节点' : '根'}</small><strong>{node.title}</strong>{node.reference_unavailable ? <small>公共引用当前不可查看</small> : node.concept_id && <small>↗ 公共引用</small>}</button>)}</div>}</section><section className="tree-inspector" aria-label="所选节点属性"><h2>节点属性</h2><label>名称<input value={selected.title} maxLength={80} onChange={(event) => updateNode(selected.id, { title: event.target.value })} /></label><label>私有备注<textarea value={selected.note} onChange={(event) => updateNode(selected.id, { note: event.target.value })} /></label><label>父节点<select value={selected.parent_id ?? ''} disabled={selected.id === draft.root_id} onChange={(event) => updateNode(selected.id, { parent_id: event.target.value })}><option value="" disabled>根节点</option>{draft.nodes.filter((node) => node.id !== selected.id && !isDescendant(draft, node.id, selected.id)).map((node) => <option key={node.id} value={node.id}>{node.title}</option>)}</select></label>{view === 'canvas' && <div className="tree-coordinates"><label>横向位置<input type="number" value={selected.x} onChange={(event) => updateNode(selected.id, { x: Number(event.target.value) })} /></label><label>纵向位置<input type="number" value={selected.y} onChange={(event) => updateNode(selected.id, { y: Number(event.target.value) })} /></label></div>}<button className="button" onClick={addChild}>在此新增子节点</button><h3>关联可见世界树概念</h3>{requestedLink && <div className="export-boundary" role="status">{pendingConcept ? <>从公共概念带入：{pendingConcept.title}。<button className="button" type="button" onClick={() => void link(pendingConcept)}>关联到当前节点</button></> : pendingConceptStatus}</div>}<form className="tree-create" onSubmit={search}><label>搜索概念<input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="例如：汽车" required /></label><button className="button" disabled={searching}>{searching ? '搜索中…' : '搜索'}</button></form>{selected.reference_unavailable ? <p>关联的公共知识当前不可查看。保存其他节点时，服务端会按原节点保留此关联；不会显示目标身份。</p> : selected.concept_id && <p>已关联：<PublicReference id={selected.concept_id} scenario={scenario} returnTo={returnTo} /> <button className="text-button" onClick={() => updateNode(selected.id, { concept_id: null })}>移除</button></p>}{matches.length > 0 && <ul className="tree-matches">{matches.map((concept) => <li key={concept.concept_id}><span>{concept.title}</span><button className="button" disabled={!concept.capabilities.includes('reference')} onClick={() => link(concept)}>{concept.capabilities.includes('reference') ? '关联' : '不可引用'}</button></li>)}</ul>}</section></div></div>
}
