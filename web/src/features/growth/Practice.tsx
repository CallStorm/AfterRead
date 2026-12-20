import { useState } from 'react'
import { Evidence } from '../knowledge/Knowledge'
import { More, useFeed, useItem, useWrite } from '../reading/data'
import { local, Picker, Plan, type Draft } from './Plan'
import './growth.css'

const labels = { amend: '调整计划', attempt: '尝试', result: '记录结果', not_yet: '还没尝试', postpone: '推迟', stop: '停止跟进' }
const states = { planned: '已计划', tried: '已尝试', reviewed: '已回顾', stopped: '已停止' }
type Kind = keyof typeof labels
type Event = {
  event_id: string; seq: number; kind: Kind | 'plan'; occurred_at: string; text?: string
  source_ids: string[]; next_followup_at?: string; expected_result?: string
}
type Practice = {
  practice_id: string; plan: Event; state: keyof typeof states; last_seq: number; next_followup_at?: string
}
const time = (iso: string) => new Date(iso).toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })

export function PlanButton({ token, source }: { token: string; source: string }) {
  const [open, setOpen] = useState(false)
  return <>
    <button className="quiet" onClick={() => setOpen(true)}>制定实践</button>
    {open && <Plan token={token} source={source} close={() => setOpen(false)} />}
  </>
}

function History({ path }: { path: string }) {
  const events = useFeed<Event>(path + '/events')
  return <div className="stack">
    {events.items.map(event => <section className="practice-event" key={event.event_id}>
      <small>第 {event.seq} 条 · {time(event.occurred_at)}</small>
      <strong>{event.kind === 'plan' ? '制定计划' : labels[event.kind]}</strong>
      {event.text && <div>{event.text}</div>}
      {event.next_followup_at && <small>回访时间　{time(event.next_followup_at)}</small>}
      <Evidence ids={event.source_ids} />
    </section>)}
    <More feed={events} />
  </div>
}

function Follow({ item, token, saved }: { item: Practice; token: string; saved: () => void }) {
  const [kind, setKind] = useState<Kind>('attempt')
  const [seq, setSeq] = useState(item.last_seq)
  const [text, setText] = useState('')
  const [occurred, setOccurred] = useState(local())
  const [next, setNext] = useState('')
  const [ids, setIds] = useState<string[]>([])
  const { write, busy, error } = useWrite(token)
  const required = kind === 'attempt' || kind === 'result' || (kind === 'amend' && !ids.length)
  async function submit() {
    if (kind === 'stop' && !window.confirm('停止后不再提醒，已有记录仍会保留。确定停止？')) return
    const result = await write('/practices/' + item.practice_id + '/events', {
      kind, expected_seq: seq, text: text.trim() || undefined, occurred_at: new Date(occurred).toISOString(),
      next_followup_at: next && kind !== 'stop' ? new Date(next).toISOString() : undefined,
      source_ids: kind === 'amend' && ids.length ? ids : undefined,
    })
    if (result) saved()
  }

  return <form onSubmit={e => { e.preventDefault(); void submit() }}>
    <fieldset disabled={busy} className="stack">
      <div className="pair">
        <label>回访动作<select value={kind} onChange={e => setKind(e.target.value as Kind)}>
          {Object.entries(labels).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        </select></label>
        <label>发生时间<input type="datetime-local" required value={occurred} onChange={e => setOccurred(e.target.value)} /></label>
      </div>
      <label>回访记录<textarea value={text} required={required} onChange={e => setText(e.target.value)}
        placeholder={required ? '具体做了什么，观察到了什么？' : '选填'} /></label>
      {kind === 'amend' && <Picker ids={ids} change={setIds} />}
      {kind !== 'stop' && <label>下次回访<input type="datetime-local" required={kind === 'postpone'}
        value={next} onChange={e => setNext(e.target.value)} /></label>}
      {error && <small role="alert">{error}</small>}
      {seq !== item.last_seq && !busy && <div role="alert">
        另一个窗口更新了记录。请查看回访历史后再继续。
        <button className="quiet" type="button" onClick={() => setSeq(item.last_seq)}>已核对最新记录</button>
      </div>}
      <button disabled={seq !== item.last_seq || (required && !text.trim())}>保存回访</button>
    </fieldset>
  </form>
}

function Row({ item, token, focus }: { item: Practice; token: string; focus: boolean }) {
  const [form, setForm] = useState(focus)
  const [history, setHistory] = useState(false)
  const [saved, setSaved] = useState(false)
  const path = '/practices/' + item.practice_id
  const { write, busy, error } = useWrite(token)
  const [show, setShow] = useState(false)
  return <article className="paper stack practice">
    <div className="line between">
      <span className="tag">{states[item.state]}</span>
      {item.next_followup_at && <small>下次回访　{time(item.next_followup_at)}</small>}
    </div>
    <h3>{item.plan.text}</h3>
    {item.plan.expected_result && <div>预期结果　{item.plan.expected_result}</div>}
    <div className="line">
      {!form && item.state !== 'stopped' && <button onClick={() => { setForm(true); setSaved(false) }}>记录回访</button>}
      {form && <button className="quiet" onClick={() => setForm(false)}>收起回访</button>}
      <button className="quiet" aria-expanded={show} onClick={() => setShow(!show)}>查看依据</button>
      <button className="quiet" aria-expanded={history} onClick={() => setHistory(!history)}>回访历史</button>
      <button className="quiet danger" disabled={busy} onClick={() => {
        if (window.confirm('删除这项实践和所有回访记录？')) void write(path, undefined, 'DELETE')
      }}>删除实践</button>
    </div>
    {show && <Evidence ids={item.plan.source_ids} />}
    {saved && <small role="status">已保存回访</small>}
    {error && <small role="alert">{error}</small>}
    {form && <Follow item={item} token={token} saved={() => { setForm(false); setSaved(true) }} />}
    {history && <History path={path} />}
  </article>
}

type Counts = { total_count: number; tried_count: number }
export function Growth({ token, bookId, focus }: { token: string; bookId?: string; focus?: string }) {
  const [draft, setDraft] = useState<Draft>()
  const [filter, setFilter] = useState('')
  const query = new URLSearchParams()
  if (bookId) query.set('book_id', bookId)
  if (filter) query.set('state', filter)
  const list = useFeed<Practice, Counts>('/practices?' + query)
  const selected = useItem<Practice>('/practices/' + focus, !!focus && !filter)
  const pending = useFeed<Draft>('/drafts?state=pending', !bookId)
  const { write, busy, error } = useWrite(token)
  const totals = list.data?.pages[0]
  const first = !filter && !selected.error && selected.data
  return <section className="stack growth">
    <div className="line between">
      <h3>{bookId ? '关联实践' : '成长回顾'}</h3>
      <select aria-label="筛选实践" value={filter} onChange={e => setFilter(e.target.value)}>
        <option value="">全部状态</option>
        {Object.entries(states).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
    </div>
    {totals && <div>共 {totals.total_count} 项实践，已尝试 {totals.tried_count} 项</div>}
    {!bookId && pending.items.map(d => d.content?.kind === 'practice' &&
      <div className="paper line between" key={d.draft_id}>
        <strong>{d.content.plan}</strong><button onClick={() => setDraft(d)}>核对实践草稿</button>
        <button className="quiet danger" disabled={busy} onClick={() => {
          if (window.confirm('确认拒绝这项实践草稿？')) void write('/drafts/' + d.draft_id + '/state',
            { expected_revision: d.revision, state: 'rejected' })
        }}>拒绝实践草稿</button>
      </div>)}
    {!bookId && <More feed={pending} />}
    {error && <small role="alert">{error}</small>}
    {draft && <Plan token={token} initial={draft} close={() => setDraft(undefined)} />}
    {totals?.total_count === 0 && !filter && <small>从笔记或知识卡选择「制定实践」，记录想尝试的事。</small>}
    {first && <Row key={first.practice_id} token={token} item={first} focus />}
    {list.items.map(item => first && item.practice_id === first.practice_id ? null :
      <Row key={item.practice_id} token={token} item={item} focus={false} />)}
    <More feed={list} />
  </section>
}
