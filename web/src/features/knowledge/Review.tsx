import { createContext, lazy, Suspense, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api, ApiError, messageFor } from '../../clients/http'
import { More, useFeed, useItem, useWrite } from '../reading/data'
import type { Card, Version } from './Knowledge'
import './review.css'

type Mode = 'due' | 'self'
type Start = { cardId: string; mode: Mode; key: string }
type Question = { attempt_id: string; question: string; started_at: string; hint_used: boolean }
type Result = {
  attempt_id: string; answer: string; answered_at: string; question: string
  schedule_effect: keyof typeof outcomes; next_due_at?: string
}
type Compared = { attempt: Result; version?: Version; version_available: boolean; current_changed: boolean }

const outcomes = {
  advanced: '已推进温习计划', stale_version: '观点已更新，这次回答保留在原版，未改变温习计划',
  already_advanced: '本期已在其他窗口完成，未重复推进', unscheduled: '自主温习，未改变温习计划',
  inactive: '计划未启用，本次仅保存回答',
}
const Launch = createContext<(id: string, mode: Mode | 'resume') => void>(() => {})
export const useLaunchReview = () => useContext(Launch)
const Point = lazy(() => import('./Knowledge').then(module => ({ default: module.Point })))
const date = (value: string) => new Date(value).toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })

export function ReviewGate({ token, children }: { token: string; children: ReactNode }) {
  const cache = useQueryClient()
  const [start, setStart] = useState<Start>()
  const [restore] = useState(() => /^#review\/([a-f0-9-]{36})$/i.exec(location.hash)?.[1])
  const [attempt, setAttempt] = useState(restore)

  function launch(cardId: string, mode: Mode | 'resume') {
    if (mode === 'resume') setAttempt(cardId)
    else setStart({ cardId, mode, key: crypto.randomUUID() })
    window.scrollTo(0, 0)
  }

  function leave() {
    history.replaceState(null, '', location.pathname + location.search)
    setAttempt(undefined)
    setStart(undefined)
  }

  if (!start && !attempt) return <Launch.Provider value={launch}>{children}</Launch.Provider>
  return <Review token={token} start={start} attempt={attempt} leave={leave} clear={() => {
    // Only the closed-book view remains mounted. Discard all private study results.
    cache.removeQueries({ queryKey: ['study'] })
  }} />
}

function Review({ token, start, attempt, leave, clear }: {
  token: string; start?: Start; attempt?: string; leave: () => void; clear: () => void
}) {
  const [question, setQuestion] = useState<Question>()
  const [answer, setAnswer] = useState('')
  const [hint, setHint] = useState('')
  const [result, setResult] = useState<Result>()
  const [compare, setCompare] = useState(false)
  const [loadingError, setLoadingError] = useState('')
  const pending = useRef(false)
  const { write, busy, error } = useWrite(token)
  const path = '/attempts/' + question?.attempt_id

  async function load() {
    if (pending.current) return
    pending.current = true
    setLoadingError('')
    try {
      const value = start ? await api<Question>('/cards/' + start.cardId + '/attempts', {
        method: 'POST', token, key: start.key, body: { mode: start.mode },
      }) : await api<Question>('/attempts/' + attempt)
      history.replaceState(null, '', '#review/' + value.attempt_id)
      setQuestion(value)
    } catch (err) {
      setLoadingError(messageFor(err, !start && err instanceof ApiError && err.status === 409
        ? '这道题已经作答或已退出，请回到书房。' : '无法打开题目，请检查计划或返回书房。'))
    } finally { pending.current = false }
  }

  useEffect(() => {
    clear()
    void load()
  }, [])

  useEffect(() => {
    if (!answer.trim() || result) return
    function warn(event: BeforeUnloadEvent) { event.preventDefault(); event.returnValue = true }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [answer, result])

  async function reveal() {
    const response = await write<{ hint: string }>(path + '/hint', {})
    if (response) setHint(response.value.hint)
    return !!response
  }

  async function exit() {
    if (!window.confirm('退出后本次作答将结束，未提交的回答不会保存。温习计划保持不变。')) return
    if (await write(path + '/hint?leave=true')) return leave()
    // A simultaneous submission or deletion can make the attempt inaccessible.
    try {
      await api<Question>(path)
    } catch (err) {
      if (err instanceof ApiError && [404, 409].includes(err.status)) leave()
    }
  }

  async function submit() {
    if (!answer.trim()) return
    const saved = await write<Result>(path + '/answer', { answer: answer.trim() }, 'PUT')
    if (saved) {
      history.replaceState(null, '', location.pathname + location.search)
      setResult(saved.value)
    }
  }

  return <main className="study shelf review">
    <section className="paper stack">
      <div className="line between">
        <h1>{result ? '本次回答' : '合书温习'}</h1>
        {question && !result && <button className="quiet" disabled={busy} onClick={exit}>退出温习</button>}
      </div>
      {loadingError ? <div className="stack">
        <small role="alert">{loadingError}</small>
        <div className="line"><button onClick={load}>重新读取</button><button className="quiet" onClick={leave}>回到书房</button></div>
      </div> : !question ? <small>正在准备题目…</small> : <>
        <h2>{question.question}</h2>
        {result ? <>
          <div className="answer">{result.answer}</div>
          <small role="status">{outcomes[result.schedule_effect]}
            {result.next_due_at && ' · 下次温习 ' + date(result.next_due_at)}</small>
          <div className="line">
            <button onClick={() => setCompare(true)}>对照当时的观点</button>
            <button className="quiet" onClick={leave}>回到书房</button>
          </div>
          {compare && <Comparison id={result.attempt_id} />}
        </> : <>
          <label>我的回答<textarea value={answer} onChange={e => setAnswer(e.target.value)}
            placeholder="合上书，试着用自己的话说一遍。" disabled={busy} /></label>
          <div className="line">
            <button disabled={!answer.trim() || busy} onClick={submit}>提交回答</button>
            {!hint && <button className="quiet" disabled={busy} onClick={reveal}>给我提示</button>}
            {(hint || question.hint_used) && <small>已使用提示</small>}
          </div>
          {hint && <div className="answer">{hint}</div>}
        </>}
      </>}
      {error && <small role="alert">{error}</small>}
    </section>
  </main>
}

function Comparison({ id }: { id: string }) {
  const detail = useItem<Compared>('/attempts/' + id + '/comparison')
  if (detail.error instanceof ApiError && detail.error.code === 'ANSWER_REQUIRED') {
    return <small role="alert">这张卡还有未完成的温习。请先从书架继续作答或退出，再查看对照。</small>
  }
  if (detail.error) return <small role="alert">{messageFor(detail.error)}</small>
  if (!detail.data) return <small>读取中…</small>
  const { version, version_available, current_changed } = detail.data
  if (!version_available || !version) return <small>出题时的版本已不可用。</small>
  return <section className="comparison-point stack">
    <small>出题时的第 {version.version_no} 版 {current_changed && ' · 当前观点已有更新'}</small>
    <Suspense fallback={<small>正在对照…</small>}><Point value={version} sources /></Suspense>
  </section>
}

export function AnswerHistory({ cardId }: { cardId: string }) {
  const feed = useFeed<Result>('/cards/' + cardId + '/answers')
  const [selected, select] = useState('')
  return <div className="stack">
    {feed.isSuccess && !feed.items.length && <small>还没有已提交的回答。</small>}
    {feed.items.map(item => <div className="answer stack" key={item.attempt_id}>
      <small>{date(item.answered_at)} · {outcomes[item.schedule_effect]}</small>
      <strong>{item.question}</strong>
      <div>{item.answer}</div>
      <button className="quiet" onClick={() => select(selected === item.attempt_id ? '' : item.attempt_id)}>
        对照当时的观点
      </button>
      {selected === item.attempt_id && <Comparison id={selected} />}
    </div>)}
    <More feed={feed} />
  </div>
}

export function ScheduleForm({ token, card }: { token: string; card: Card }) {
  const { busy, error, write } = useWrite(token)
  const current = card.schedule
  const [when, setWhen] = useState('')
  async function apply(state: 'active' | 'paused' | 'stopped', due?: Date) {
    await write('/cards/' + card.card_id + '/schedule', {
      state, expected_revision: current?.revision, next_due_at: due?.toISOString(),
    }, 'PUT')
  }
  return <div className="stack card-history">
    <small>{current?.state === 'active' && current.next_due_at ? '下次温习　' + date(current.next_due_at)
      : current?.state === 'paused' ? '计划已暂停' : '尚未启用提醒'} · 已完成 {current?.completed_count ?? 0} 次</small>
    <div className="line">
      <label>下次温习时间<input type="datetime-local" disabled={busy} value={when} onChange={e => setWhen(e.target.value)} /></label>
      <button disabled={busy || !when} onClick={() => apply('active', new Date(when))}>设置时间</button>
    </div>
    <div className="line">
      <button className="quiet" disabled={busy} onClick={() => apply('active', new Date())}>今天温习</button>
      {current?.state === 'paused' && current.next_due_at &&
        <button className="quiet" disabled={busy} onClick={() => apply('active', new Date(current.next_due_at!))}>
          恢复原时间
        </button>}
      {current?.state === 'active' && <button className="quiet" disabled={busy} onClick={() => apply('paused')}>暂停提醒</button>}
      {current && current.state !== 'stopped' &&
        <button className="quiet danger" disabled={busy} onClick={() => apply('stopped')}>停止提醒</button>}
    </div>
    {error && <small role="alert">{error}</small>}
  </div>
}
