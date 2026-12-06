import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { api } from '../../api/client'
import { isMock } from '../../api/mode'
import { useScenario } from '../account/ScenarioContext'
import { authorShares, type ReceiveCode } from './authorTransport'
import { localTimeLabel } from './timeLabel'

const authorContractReady = import.meta.env.VITE_AUTHOR_SHARE_V1 === 'enabled'

export function ReceiveCodePage() {
  const { scenario } = useScenario()
  const [label, setLabel] = useState('')
  const [code, setCode] = useState<ReceiveCode | null>(null)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const holder = useRef('')
  const request = useRef(0)
  useEffect(() => { request.current += 1; holder.current = ''; setCode(null) }, [scenario])
  useEffect(() => {
    if (!code || isMock) return
    const deadline = Date.parse(code.expires_at)
    if (!Number.isFinite(deadline)) return
    const timer = window.setTimeout(() => { setCode(null); setStatus('领取码已到期，请重新生成。') }, Math.max(0, deadline - Date.now()))
    return () => clearTimeout(timer)
  }, [code])
  useEffect(() => {
    if (isMock) return
    async function recheck() {
      if (!holder.current) return
      try {
        const me = await api.me(scenario)
        if (me.account.id !== holder.current) { holder.current = ''; setCode(null); setStatus('当前账号已变化，旧领取码已从页面清除。') }
      } catch { holder.current = ''; setCode(null); setStatus('会话无法核对，领取码已从页面清除。') }
    }
    window.addEventListener('focus', recheck)
    return () => window.removeEventListener('focus', recheck)
  }, [scenario])
  async function issue(event: FormEvent) {
    event.preventDefault(); const current = ++request.current; setCode(null); setStatus(''); setBusy(true)
    try {
      const actor = isMock ? null : await api.me(scenario)
      const result = isMock ? { receive_code: 'synthetic-code-never-valid-for-api', label, expires_at: '合成演示' } : await authorShares.issueCode(label)
      if (current === request.current) { holder.current = actor?.account.id ?? ''; setCode(result); setStatus(isMock ? '合成领取码仅供界面演示，真实服务不接受。' : '领取码已生成。请只交给你信任的分享作者；新码会替换旧码。') }
    } catch { if (current === request.current) setStatus('暂时无法生成领取码，请重新登录或稍后重试。') }
    finally { if (current === request.current) setBusy(false) }
  }
  return <div className="simple-page author-share"><Link className="back" to="/app/my-trees">← 我的知识库</Link><div className="eyebrow">PERSONAL TREE / READER</div><h1>生成分享领取码</h1><p>只有当前已核验账号可以生成一次性领取码。把码交给指定作者后，对方仍须让你预览分享范围；不要公开发布此码。</p>
    {!isMock && !authorContractReady ? <p className="author-wait">领取码合同尚未冻结；真实模式暂不开放生成。</p> : <form className="author-code-form" onSubmit={issue}><label>给作者看的读者标签 <input required maxLength={40} value={label} onChange={(event) => setLabel(event.target.value)} placeholder="例如：读者 B（不要输入邮箱）" /></label><button className="button primary" disabled={busy || label.includes('@')}>{busy ? '正在生成…' : '生成一次性领取码'}</button></form>}
    {status && <p role="status">{status}</p>}{code && <div className="author-code-result"><p>标签：{code.label} · 到期：{isMock ? '合成演示' : localTimeLabel(code.expires_at)}</p><code>{code.receive_code}</code><button className="button" onClick={() => navigator.clipboard.writeText(code.receive_code).then(() => setStatus('已复制领取码。')).catch(() => setStatus('复制失败，请手动选择领取码。'))}>复制领取码</button></div>}
  </div>
}
