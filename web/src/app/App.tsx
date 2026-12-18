import { useEffect, useState } from 'react'
import { checkReadiness, type Readiness } from '../clients/http'
import mark from '../mark.svg'
import landscape from '../lychee.png'
import './app.css'

const date = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'full' })
const time = new Intl.DateTimeFormat('zh-CN', { timeStyle: 'medium' })

export function App() {
  const [result, setResult] = useState<Readiness | null>(null)
  const [checkedAt, setCheckedAt] = useState(new Date())

  async function refresh() {
    setResult(null)
    const next = await checkReadiness()
    setCheckedAt(new Date())
    setResult(next)
  }

  useEffect(() => { void refresh() }, [])

  const failed = result?.state === 'unavailable'
  return (
    <div className="workspace">
      <header>
        <div className="brand"><img src={mark} alt="" />掩卷<span>AfterRead</span></div>
        <time dateTime={checkedAt.toISOString()}>{date.format(checkedAt)}</time>
      </header>
      <main>
        <img className="landscape" src={landscape} alt="" />
        <div className="intro">
          <div role="status" aria-atomic="true">
            <h1>{!result ? '正在连接书房' : failed ? '暂时无法连接' : '书房已就绪'}</h1>
            <p>{failed ? '请稍后重试，重新连接书房。' : '掩卷沉思，读有所获。'}</p>
            {failed && result.reference && <small>请求编号　{result.reference}</small>}
          </div>
          <div className="actions">
            <button type="button" aria-disabled={!result} onClick={result ? refresh : undefined}>
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none"
                stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"
                aria-hidden="true">
                <path d="M20 10a8.3 8.3 0 1 0-.9 6M20 4v6h-6" />
              </svg>
              {!result ? '正在检查' : failed ? '重试' : '刷新状态'}
            </button>
            {result?.state === 'ready' && <small>上次检查　{time.format(checkedAt)}</small>}
          </div>
        </div>
      </main>
    </div>
  )
}
