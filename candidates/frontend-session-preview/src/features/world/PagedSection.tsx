import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ApiError } from '../../api/client'
import type { Page } from '../../api/types'
import { RestoreBudgetError } from './relationReturn'

export type RestorePosition = { pages: number; id: string; scroll: number; unavailable?: boolean }
type State<T> = { key: string; items: T[]; cursor: string | null; pages: number; loading: boolean; more: boolean; error: number; restored: boolean }
const blank = <T,>(key: string): State<T> => ({ key, items: [], cursor: null, pages: 0, loading: true, more: false, error: 0, restored: false })

export function PagedSection<T>({ pageKey, load, empty, children, restore, onInvalid, restoreKey, restoreMaxPages = 6, restoreMode = 'url', focusAfterRetry = false }: {
  pageKey: string
  load: (cursor?: string, automatic?: boolean) => Promise<Page<T>>
  empty: string
  children: (items: T[], pages: number) => ReactNode
  restore?: RestorePosition | null
  onInvalid?: () => void
  restoreKey?: (item: T) => string
  restoreMaxPages?: number
  restoreMode?: 'url' | 'memory'
  focusAfterRetry?: boolean
}) {
  const [retry, setRetry] = useState(0)
  const [manual, setManual] = useState(false)
  const epoch = useRef(0)
  const focusNew = useRef<number | null>(null)
  const retryFocus = useRef<{ key: string; trigger: Element | null } | null>(null)
  const retryFrame = useRef<number | null>(null)
  const section = useRef<HTMLDivElement>(null)
  const status = useRef<HTMLDivElement>(null)
  const errorStatus = useRef<HTMLDivElement>(null)
  const [state, setState] = useState<State<T>>(blank(''))
  const restorePages = manual ? 1 : Math.min(restoreMaxPages, Math.max(1, restore?.pages ?? 1))
  const restoreId = manual ? '' : restore?.id ?? ''
  const restoreScroll = restore?.scroll ?? 0
  const restoreUnavailable = !manual && restore?.unavailable === true
  useEffect(() => setManual(false), [pageKey])
  useEffect(() => () => { if (retryFrame.current !== null) cancelAnimationFrame(retryFrame.current); retryFocus.current = null }, [pageKey])
  useEffect(() => {
    const request = ++epoch.current
    let active = true
    setState(blank(pageKey))
    ;(async () => {
      try {
        const items: T[] = []
        let cursor: string | null = null
        let pages = 0
        do {
          const page = await load(cursor ?? undefined, Boolean(restore && !manual))
          items.push(...page.items)
          cursor = page.next_cursor
          pages += 1
        } while (cursor && pages < restorePages)
        if (active && epoch.current === request) setState({ key: pageKey, items, cursor, pages, loading: false, more: false, error: 0, restored: Boolean(restoreId || restoreUnavailable) })
      } catch (failure) {
        if (active && epoch.current === request) setState({ ...blank<T>(pageKey), loading: false, error: failure instanceof RestoreBudgetError ? -2 : failure instanceof ApiError ? failure.status : -1 })
      }
    })()
    return () => { active = false }
  }, [pageKey, retry, restorePages, restoreId, restoreUnavailable, manual])
  const current = state.key === pageKey ? state : blank<T>(pageKey)
  useEffect(() => { if (current.error) errorStatus.current?.focus() }, [current.error, pageKey])
  useEffect(() => {
    if (current.loading || current.error) return
    if (focusNew.current !== null) {
      const index = focusNew.current
      focusNew.current = null
      const entries = section.current?.querySelectorAll<HTMLElement>('[data-r8-id]')
      ;(entries?.[index] ?? entries?.[entries.length - 1] ?? status.current)?.focus()
      return
    }
    if (!current.restored) return
    const entries = section.current?.querySelectorAll<HTMLElement>('[data-r8-id]')
    const target = Array.from(entries ?? []).find((entry) => entry.dataset.r8Id === restoreId)
    const originalPath = window.location.pathname + window.location.search
    requestAnimationFrame(() => {
      if (!section.current?.isConnected || window.location.pathname + window.location.search !== originalPath) return
      if (restoreUnavailable) {
        status.current?.focus()
        status.current?.scrollIntoView({ block: 'center' })
        return
      }
      if (target) {
        target.focus({ preventScroll: true })
        window.scrollTo({ top: Math.max(0, Math.min(restoreScroll, document.documentElement.scrollHeight)), behavior: 'instant' })
        if (target.getBoundingClientRect().bottom < 0 || target.getBoundingClientRect().top > window.innerHeight) target.scrollIntoView({ block: 'center' })
      } else if (restoreMode === 'url') {
        const url = new URL(window.location.href)
        for (const key of ['r8_anchor', 'r8_pages', 'r8_scroll']) url.searchParams.delete(key)
        url.searchParams.set('r10_pages', String(restorePages))
        url.searchParams.set('r10_notice', 'position_unavailable')
        window.history.replaceState(window.history.state, '', url.pathname + url.search)
        status.current?.focus()
        status.current?.scrollIntoView({ block: 'center' })
      } else {
        status.current?.focus()
        status.current?.scrollIntoView({ block: 'center' })
      }
    })
  }, [current.loading, current.error, current.items, current.restored, restoreId, restoreScroll, restoreUnavailable, restorePages, restoreMode])
  useEffect(() => {
    if (!focusAfterRetry || current.loading || current.error || current.restored || !retryFocus.current) return
    const pending = retryFocus.current
    retryFocus.current = null
    if (pending.key !== pageKey) return
    const target = section.current?.querySelector<HTMLElement>('[data-r8-id]') ?? status.current
    retryFrame.current = requestAnimationFrame(() => {
      retryFrame.current = null
      if (!section.current?.isConnected || !target?.isConnected) return
      const focused = document.activeElement
      if (focused !== document.body && focused !== pending.trigger) return
      target.focus({ preventScroll: true })
      target.scrollIntoView({ block: 'nearest' })
    })
  }, [current.loading, current.error, current.items, current.restored, focusAfterRetry, pageKey])
  async function more() {
    if (!current.cursor || current.more || current.error) return
    const cursor = current.cursor
    const request = epoch.current
    const oldCount = current.items.length
    setState((old) => old.key === pageKey ? { ...old, more: true } : old)
    try {
      const page = await load(cursor, false)
      if (epoch.current !== request) return
      focusNew.current = oldCount
      setState((old) => old.key === pageKey && old.cursor === cursor ? { ...old, items: [...old.items, ...page.items], cursor: page.next_cursor, pages: old.pages + 1, more: false, restored: false } : old)
    } catch {
      focusNew.current = null
      setState((old) => epoch.current === request && old.key === pageKey ? { ...blank<T>(pageKey), loading: false, error: -1 } : old)
    }
  }
  if (current.loading) return <div className="state" role="status">正在按当前权限读取可查看内容…</div>
  if (current.error) return <div className="state" role="alert" tabIndex={-1} ref={errorStatus}>{current.error === -2 ? '本次自动定位已达上限，原位置未恢复。可按当前权限手动读取。' : current.error === 422 ? '不支持的筛选条件。请清除后重试。' : '当前列表无法确认，已清除旧内容。'}{current.error === -2 ? <button className="button" onClick={() => setManual(true)}>手动读取当前列表</button> : current.error === 422 && onInvalid ? <button className="button" onClick={onInvalid}>清除筛选条件</button> : <button className="button" onClick={() => { if (focusAfterRetry) retryFocus.current = { key: pageKey, trigger: document.activeElement }; setRetry((value) => value + 1) }}>重新读取</button>}</div>
  const found = current.items.some((item) => restoreKey ? restoreKey(item) === restoreId : typeof item === 'object' && item !== null && Object.values(item).includes(restoreId))
  return <div ref={section}>{current.items.length ? children(current.items, current.pages) : <div className="empty">{empty}</div>}
    <div className="page-status" ref={status} tabIndex={-1} role="status">已显示 {current.items.length} 项当前可查看内容。{current.restored && restoreUnavailable ? '原位置当前不可恢复；已重新读取仍可查看的结果。' : current.restored && restoreId && !found ? '原位置当前不可恢复，已回到安全列表。' : !current.cursor ? '已到末页。' : ''}</div>
    {current.cursor && <div className="page-more"><button className="button" disabled={current.more} onClick={() => void more()}>{current.more ? '正在读取下一页…' : '加载更多'}</button></div>}</div>
}
