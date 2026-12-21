import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../clients/http'
import { streamRun } from '../../clients/events'
import { useItem, useWrite } from '../reading/data'
import { AnswerDetails, type Scenario } from './AnswerDetails'
import { Review, type Observation } from '../profile/Learning'
import type { Draft } from '../knowledge/Knowledge'

const Editor = lazy(() => import('../knowledge/DraftEditor').then(m => ({ default: m.DraftEditor })))
const states = { pending: '等待启动', running: '回答中', cancelled: '已取消', done: '已完成', failed: '未能完成', unknown: '结果未知，可能已产生费用，请先核实。' }
type Run = { scenario: Scenario; state: keyof typeof states; draft_ids: string[]
  answer?: { message_id: string; body?: string; state: string; citations?: { source_id: string; location?: string }[] } }

function Waiting() {
  const [seconds, setSeconds] = useState(0)
  useEffect(() => {
    const start = Date.now()
    const timer = window.setInterval(() => setSeconds(Math.floor((Date.now() - start) / 1000)), 1000)
    return () => window.clearInterval(timer)
  }, [])
  return <small className="wait-time">{seconds} 秒{seconds >= 15 && ' · 正在等待模型返回，可随时停止'}</small>
}

export function useDiscussion(token: string) {
  const cache = useQueryClient()
  const [active, setActive] = useState('')
  const [text, setText] = useState('')
  const [progress, show] = useState('')
  const [failed, setFailed] = useState('')
  const controller = useRef<AbortController | null>(null)
  const mounted = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false; controller.current?.abort() }
  }, [])
  async function start(id: string) {
    if (!mounted.current || controller.current) return
    const request = new AbortController()
    controller.current = request
    setActive(id)
    setFailed('')
    setText('')
    show('正在核对授权…')
    try {
      await streamRun(id, token, request.signal, event => {
        if (event.type === 'TEXT_MESSAGE_CONTENT' && typeof event.delta === 'string') {
          show('')
          setText(previous => previous + event.delta)
        } else if (event.name === 'afterread.progress') show('正在补查 · 第 ' + event.value?.round + ' 轮')
      })
    } catch {
      if (!request.signal.aborted) setFailed(id)
      show('连接中断，正在核对保存状态…')
    } finally {
      if (mounted.current) {
        await cache.invalidateQueries({ queryKey: ['study', '/ai-runs/' + id] })
        show('')
        setActive('')
      }
      controller.current = null
    }
  }
  return { active, start, text, progress, failed, disconnect: () => controller.current?.abort() }
}

function Proposal({ id, token }: { id: string; token: string }) {
  const [open, toggle] = useState(false)
  const draft = useItem<Draft | Observation>('/drafts/' + id)
  if (!draft.data || !['pending', 'deferred'].includes(draft.data.state)) return null
  if (draft.data.content?.kind === 'profile') return <Review key={draft.data.revision} draft={draft.data as Observation} token={token} />
  return <>
    <button className="quiet" onClick={() => toggle(true)}>查看待审草稿</button>
    {open && <Suspense fallback={null}><Editor token={token} draft={draft.data as Draft} readingId={(draft.data as Draft).reading_id}
      close={() => toggle(false)} /></Suspense>}
  </>
}

export function Discussion({ token, id, stream }: {
  token: string; id: string; stream: ReturnType<typeof useDiscussion>
}) {
  const path = '/ai-runs/' + id
  const live = stream.active === id
  const { busy, write, error } = useWrite(token)
  const [since, reset] = useState(Date.now)
  const run = useQuery({
    queryKey: ['study', path], queryFn: ({ signal }) => api<Run>(path, { signal }), retry: false,
    refetchInterval: q => !live && q.state.data?.state === 'running' && Date.now() - since < 60000 ? 1500 : false,
  })
  const state = run.data?.state
  const answer = run.data?.answer
  const visible = live && state !== 'cancelled' ? stream.text : answer?.body
  return <div className="stack reply">
    <div className="line">
      <strong className="speaker">阅读秘书</strong>
      {live && !visible && <Waiting />}
      <small>{live ? stream.progress || '回答中' : state && states[state]}</small>
      {!stream.active && state === 'pending' && !run.isError &&
        <button className="quiet" onClick={() => { reset(Date.now()); void stream.start(id) }}>开始回答</button>}
      {(live || state === 'running') && <button disabled={busy} className="quiet" onClick={async () => {
        if (await write(path + '/cancel') && live) stream.disconnect()
      }}>停止回答</button>}
      {(run.isError || (!live && state === 'running')) && <button className="quiet"
        onClick={() => { reset(Date.now()); void run.refetch() }}>刷新状态</button>}
    </div>
    {stream.failed === id && !live && state === 'pending' &&
      <small role="alert">尚未启动。请核对网关、授权和模型偏好后再试。</small>}
    {error && <small role="alert">{error}</small>}
    {visible && <div className="question-text" aria-live="polite">{visible.split(/(\*\*[^*\n]+\*\*)/g).map((part, i) =>
      i % 2 ? <strong key={i}>{part.slice(2, -2)}</strong> : part)}</div>}
    {!live && answer?.state === 'interrupted' && <small>以上为已保存的片段。</small>}
    {!live && answer?.citations?.map((c, i) =>
      <a key={c.source_id} target="_blank" rel="noreferrer" className="quote-link" href={'#source/' + c.source_id}>核对原文 {i + 1} {c.location}</a>)}
    {!live && run.data && answer && answer.state !== 'partial' &&
      <AnswerDetails scenario={run.data.scenario} key={answer.message_id} id={answer.message_id} token={token} complete={answer.state === 'complete'} />}
    {!live && run.data?.draft_ids.map(d => <Proposal key={d} token={token} id={d} />)}
  </div>
}
