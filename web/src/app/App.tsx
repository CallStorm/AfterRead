import { useEffect, useState } from 'react'
import { checkReadiness, type Readiness } from '../clients/http'
import { Session } from './Session'
import mark from '../mark.svg'
import landscape from '../lychee.png'
import './app.css'

const date = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'full' })

export function App() {
  const [result, setResult] = useState<Readiness | null>(null)
  const [checking, setChecking] = useState(true)

  async function refresh() {
    setChecking(true)
    setResult(await checkReadiness())
    setChecking(false)
  }

  useEffect(() => { void refresh() }, [])
  const failed = result?.state === 'unavailable'
  return (
    <div className="workspace">
      <header>
        <div className="brand"><img src={mark} alt="" />掩卷<span>AfterRead</span></div>
        <div className="connection">
          <time>{date.format(new Date())}</time>
          <h2 aria-live="polite" className={failed ? 'offline' : ''}>
            {checking ? '正在检查' : failed ? '暂时离线' : '书房已就绪'}
          </h2>
          <button className="quiet" type="button" aria-disabled={checking}
            onClick={checking ? undefined : refresh} aria-label={failed ? '重试' : '刷新状态'}
            title={failed ? '重试' : '刷新状态'}>
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none"
              stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"
              aria-hidden="true">
              <path d="M20 10a8.3 8.3 0 1 0-.9 6M20 4v6h-6" />
            </svg>
            {failed && '重试'}
          </button>
        </div>
      </header>
      {result?.state === 'ready' ? <Session /> : (
        <main className="scene">
          <img className="landscape" src={landscape} alt="" />
          <div className="intro" role="status">
            <h1>{failed ? '暂时无法连接' : '正在连接书房'}</h1>
            <p>{failed ? '请检查连接，点击右上角的「重试」。' : '掩卷沉思，读有所获。'}</p>
            {failed && result.reference && <small>请求编号　{result.reference}</small>}
          </div>
        </main>
      )}
    </div>
  )
}
