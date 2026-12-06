import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'

type SessionRow = { key: number; current: boolean; created: string; expires: string }
type Failure = 401 | 403 | 404 | 409 | 422 | 503
const firstRows: SessionRow[] = Array.from({ length: 20 }, (_, index) => ({
  key: index, current: index === 0,
  created: index === 1 ? '创建时间未记录' : `2026-12-07 ${String(8 + Math.floor(index / 3)).padStart(2, '0')}:00 UTC`,
  expires: '2026-12-08 20:00 UTC',
}))
const nextRows: SessionRow[] = [20, 21].map((key) => ({ key, current: false, created: '2026-12-06 09:00 UTC', expires: '2026-12-08 20:00 UTC' }))
const initialRows = [...firstRows, ...nextRows]
const failureCopy: Record<Failure, string> = {
  401: '当前登录已失效。原会话列表已清除，请重新登录。',
  403: '请求校验失败，未结束任何会话。请刷新当前页后重试。',
  404: '该会话不存在，或当前账户不可操作。未显示目标信息。',
  409: '当前会话请使用“退出登录”；如操作状态已变化，请重新读取。',
  422: '当前请求或续页条件无效，请重新读取后操作。',
  503: '当前无法完成操作，请稍后重试。',
}

export function SessionPreview() {
  const [rows, setRows] = useState(initialRows)
  const [page, setPage] = useState(0)
  const [target, setTarget] = useState<number | 'all' | null>(null)
  const [failure, setFailure] = useState<Failure | null>(null)
  const [notice, setNotice] = useState('')
  const heading = useRef<HTMLHeadingElement>(null)
  const listHeading = useRef<HTMLHeadingElement>(null)
  const loginHeading = useRef<HTMLHeadingElement>(null)
  const dialogHeading = useRef<HTMLHeadingElement>(null)
  const dialog = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement | null>(null)
  const status = useRef<HTMLParagraphElement>(null)
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      if (document.activeElement === document.body || document.activeElement === document.documentElement) heading.current?.focus({ preventScroll: true })
    })
    return () => cancelAnimationFrame(frame)
  }, [])
  useEffect(() => {
    if (target === null) return
    const frame = requestAnimationFrame(() => dialogHeading.current?.focus({ preventScroll: true }))
    return () => cancelAnimationFrame(frame)
  }, [target])
  function cancel() {
    setTarget(null)
    requestAnimationFrame(() => trigger.current?.focus({ preventScroll: true }))
  }
  function finish() {
    if (target === null) return
    setRows((previous) => target === 'all' ? previous.filter((row) => row.current) : previous.filter((row) => row.key !== target))
    setPage(0)
    setTarget(null)
    setFailure(null)
    setNotice('合成演示：操作已完成。此页面没有调用服务器，也没有结束真实会话。')
    requestAnimationFrame(() => status.current?.focus({ preventScroll: true }))
  }
  function changePage(next: number) {
    setPage(next)
    requestAnimationFrame(() => listHeading.current?.focus({ preventScroll: true }))
  }
  const displayed = rows.slice(page * 20, (page + 1) * 20)
  return <main className="simple-page session-preview">
    <div className="eyebrow">ACCOUNT / SESSIONS · 合成预览</div>
    <h1 ref={heading} tabIndex={-1}>登录会话</h1>
    <p className="state" role="status">此页仅用合成数据演示界面。没有连接会话管理 API，按钮不会结束真实会话。</p>
    <p>每条仅显示通用会话名称及允许展示的时间。当前会话由未来服务端识别；“其他浏览器会话”不代表独立设备。</p>
    {failure === 401 ? <div className="state" role="alert"><h2 ref={loginHeading} tabIndex={-1}>请重新登录</h2><p>{failureCopy[401]}</p><Link className="button primary" to="/login">前往登录</Link></div> : <>
      <div className="session-toolbar"><h2 ref={listHeading} tabIndex={-1}>当前可查看会话</h2><button className="button" type="button" disabled={!rows.some((row) => !row.current)} onClick={(event) => { trigger.current = event.currentTarget; setTarget('all'); setNotice('') }}>结束所有其他会话</button></div>
      <ol className="session-list" start={page * 20 + 1}>{displayed.map((row) => <li key={row.key} className="info-card"><div><strong>{row.current ? '当前会话' : '其他浏览器会话'}</strong><p>创建：{row.created}</p><p>到期：{row.expires}</p></div>{row.current ? <span>当前项请使用现有“退出登录”</span> : <button className="button" type="button" onClick={(event) => { trigger.current = event.currentTarget; setTarget(row.key); setNotice('') }}>结束该会话</button>}</li>)}</ol>
      <div className="session-toolbar"><span>已加载第 {page + 1} 页</span>{page > 0 && <button className="button" type="button" onClick={() => changePage(page - 1)}>上一页</button>}{(page + 1) * 20 < rows.length && <button className="button" type="button" onClick={() => changePage(page + 1)}>继续加载下一页</button>}</div>
      {failure && <p className="state" role="alert">{failureCopy[failure]}</p>}
      {notice && <p className="state" role="status" ref={status} tabIndex={-1}>{notice}</p>}
    </>}
    <section className="session-fixtures" aria-label="合成错误状态"><h2>合成错误状态</h2><p>下列按钮只切换演示反馈，不发送请求。</p><div className="session-fixture-actions">{([401, 403, 404, 409, 422, 503] as const).map((code) => <button key={code} className="button" type="button" aria-pressed={failure === code} onClick={(event) => {
      const invokedBy = event.currentTarget
      setFailure(code); setNotice(''); setTarget(null)
      if (code === 401) {
        setRows([]); setPage(0)
        requestAnimationFrame(() => {
          if (document.activeElement === invokedBy || document.activeElement === document.body) loginHeading.current?.focus({ preventScroll: true })
        })
      }
    }}>{code} 演示</button>)}<button className="button" type="button" onClick={() => { setFailure(null); setRows(initialRows); setPage(0); setNotice('已重置合成列表。') }}>恢复演示</button></div></section>
    {target !== null && <div className="session-dialog-backdrop" onKeyDown={(event) => {
      if (event.key === 'Escape') cancel()
      if (event.key !== 'Tab') return
      const buttons = dialog.current?.querySelectorAll<HTMLButtonElement>('button')
      if (!buttons?.length) return
      const first = buttons[0], last = buttons[buttons.length - 1]
      if (event.shiftKey && (document.activeElement === first || document.activeElement === dialogHeading.current)) { event.preventDefault(); last.focus() }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
    }}><div ref={dialog} className="session-dialog" role="dialog" aria-modal="true" aria-labelledby="session-confirm-heading" aria-describedby="session-confirm-help"><h2 id="session-confirm-heading" ref={dialogHeading} tabIndex={-1}>确认结束{target === 'all' ? '所有其他会话' : '该会话'}？</h2><p id="session-confirm-help">{target === 'all' ? '将结束当前账户的其他会话，当前会话保留。' : '此浏览器下次访问受保护内容将需要重新登录。当前会话保留。'}</p><p>合成预览不会执行真实撤销。</p><div className="session-dialog-actions"><button className="button" type="button" onClick={cancel}>取消，返回列表</button><button className="button primary" type="button" onClick={finish}>确认演示操作</button></div></div></div>}
  </main>
}
