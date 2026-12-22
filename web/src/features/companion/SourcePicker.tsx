import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { JSONContent } from '@tiptap/core'
import { ApiError, messageFor } from '../../clients/http'
import { More, useFeed, useWrite } from '../reading/data'
import { Discussion as Answer, useDiscussion } from './Discussion'
import { directory, type Binding } from '../settings/ModelPreferences'
import type { Card } from '../knowledge/Knowledge'
import { Learning, describe, scenes, type Item, type Prompt } from '../profile/Learning'
import { Recommendations } from '../library/Recommendations'
import './discussion.css'

type Scope = { token: string; readingId?: string }
type Thread = { thread_id: string; scope: 'run' | 'library'; created_at: string }
type Message = { message_id: string; source_id?: string; seq: number; speaker: string; state: string; body?: string; ai_run_id?: string }
type Grant = { grant_id: string; source_id: string; binding_id: string; granted_at: string; only_run_id?: string; revoked_at?: string; expires_at?: string }
type Note = { source_id: string; version_no: number; doc?: JSONContent }
type Comparison = { initial: string; previous: string[] }

function explain(error: unknown) {
  const text = error instanceof ApiError && error.code === 'MODEL_BINDING_CONFLICT'
    ? '接收方已变更或停用，请核对模型偏好并重新授权。'
    : '请核对来源版本、排除项、阅读进度和跨书权限。'
  return messageFor(error, text)
}

function label(model: Binding) {
  return model.alias + ' · ' + model.recipient + ' · 第 ' + model.revision + ' 版'
}


export function Permissions({ token, models, sourceId }: { token: string; models: Binding[]; sourceId?: string }) {
  const grants = useFeed<Grant>('/grants' + (sourceId ? '?source_id=' + sourceId : ''))
  const { write, error, busy } = useWrite(token, explain)
  return <div className="stack">
    <strong>{sourceId ? '这张图的授权记录' : '书房全部授权'}</strong>
    <small>撤回会取消相应任务并清除派生结果。原图与笔记原文会保留。</small>
    {grants.items.map(g => {
      const model = models.find(m => m.binding_id === g.binding_id)
      return <div className="line between" key={g.grant_id}>
        <div><a href={'#source/' + g.source_id} target="_blank" rel="noreferrer">查看原始版本</a>
          <small> · {g.only_run_id ? '仅本次' : '持续授权'} · {model ? label(model) : '绑定不可用'}
            {' · ' + new Date(g.granted_at).toLocaleString('zh-CN')}</small></div>
        {g.revoked_at ? <small>已撤回</small> : g.expires_at && Date.parse(g.expires_at) <= Date.now()
          ? <small>已过期</small> : <button disabled={busy} className="quiet"
            onClick={() => {
              if (g.only_run_id && (sourceId || !model || model.purpose === 'vision') &&
                  !window.confirm('撤回后将清除本次识别文字和基于它的校正版本，原图保留。确认撤回？')) return
              void write('/grants/' + g.grant_id, undefined, 'DELETE')
            }}>撤回授权</button>}
      </div>
    })}
    <More feed={grants} />
    {error && <small role="alert">{error}</small>}
  </div>
}

function plain(node?: JSONContent): string {
  return node?.text ?? node?.content?.map(plain).join(' ') ?? ''
}

function Question({ token, readingId, thread, model, compare, stream, messages }: Scope & {
  messages: Message[]
  stream: ReturnType<typeof useDiscussion>
  thread: string; model: Binding; compare?: Comparison
}) {
  const suffix = readingId ? '?reading_id=' + readingId : ''
  const notes = useFeed<Note>('/notes' + suffix)
  const cards = useFeed<Card>('/cards' + suffix)
  const profiles = useFeed<Item>('/profile')
  const prompts = useFeed<Prompt>('/prompts')
  const [scene, setScene] = useState('discuss')
  const scenario = compare ? 'compare' : scene
  const prompt = prompts.items.find(p => p.scenario === scenario)
  const [choices, setChoices] = useState<Record<string, string>>({})
  const [question, setQuestion] = useState('')
  const [approved, approve] = useState('')
  const consent = !!prompt && !prompts.isError && approved === scenario + ':' + prompt.revision
  function agree(value: boolean) { approve(value && prompt ? scenario + ':' + prompt.revision : '') }
  const [notice, notify] = useState('')
  const { busy, write, error } = useWrite(token, explain)
  const options = new Map<string, string>()
  for (const note of notes.items) {
    const text = plain(note.doc).trim()
    if (text) options.set(note.source_id, text.slice(0, 90) + ' · 第 ' + note.version_no + ' 版')
  }
  for (const { current } of cards.items) options.set(current.source_id, current.title + ' · 第 ' + current.version_no + ' 版')
  for (const item of profiles.items) if (!item.disabled) options.set(item.source_id, describe(item.content))
  compare?.previous.forEach((id, i) => options.set(id, '上次阅读材料 ' + (i + 1)))
  const ids = (mode: string) => Object.keys(choices).filter(id => choices[id] === mode)
  const selected = ids('selected')
  const excluded = ids('excluded')
  const answers = new Map(messages.filter(m => m.speaker === 'assistant').map(m => [m.ai_run_id, m]))
  const turns = messages.flatMap(q => {
    const a = answers.get(q.ai_run_id)
    return q.speaker === 'reader' && q.body && q.source_id && q.state === 'complete' && q.ai_run_id &&
      a?.speaker === 'assistant' && a.state === 'complete' && a.source_id && a.body && a.ai_run_id === q.ai_run_id && a.seq === q.seq + 1
      ? [{ ids: [q.source_id, a.source_id], title: q.body.slice(0, 48), seq: q.seq }] : []
  })
  const missing = [...selected, ...excluded].some(id => !options.has(id) && !turns.some(t => t.ids.includes(id)))
  async function prepare(send: boolean) {
    const result = await write<{ ai_run_id: string }>('/threads/' + thread + '/runs', {
      binding_id: model.binding_id, scenario, prompt_version_id: prompt?.prompt_version_id, question: question.trim(),
      consent: 'once', selected_source_ids: selected.length ? selected : undefined,
      exclude_source_ids: excluded.length ? excluded : undefined, initial_note_version_id: compare?.initial,
    })
    if (result) {
      setQuestion('')
      setChoices({})
      agree(false)
      if (send) void stream.start(result.value.ai_run_id)
      else notify('问题已保存，尚未发送。')
    }
  }
  return <fieldset disabled={busy} className="stack ask">
    <div className="ask-heading"><strong>向阅读秘书提问</strong><small>{label(model)}</small></div>
    <div className="scene-choice">
      {!compare && <label>讨论场景<select value={scene} onChange={e => { setScene(e.target.value); agree(false) }}>
        {(['discuss', 'guide', 'recommend', 'organize'] as const).map(k => <option value={k} key={k}>{scenes[k]}</option>)}
      </select></label>}
      {prompt && <small>{prompt.origin === 'system' ? '系统模板' : '个人模板'} · {prompt.template}</small>}
    </div>
    <More feed={prompts} />
    <div className="materials stack">
      <div className="line between"><strong>本次材料</strong><small>已选 {selected.length} · 排除 {excluded.length}</small></div>
      <small>只发送文字，不发送图片。讨论时可带入已持续授权的个人目标。持续授权且允许检索的材料可补查两轮。{!readingId && '跨书材料需先在出处与权限中允许跨书使用。'}</small>
      {[...options].map(([id, name]) => <div className="material" data-choice={choices[id]} key={id}>
        <a href={'#source/' + id} target="_blank" rel="noreferrer">{name}</a>
        <select aria-label={name} value={choices[id] ?? ''} onChange={e => {
          setChoices({ ...choices, [id]: e.target.value }); agree(false); notify('')
        }}>
          <option value="">不选</option><option value="selected">选中</option><option value="excluded">明确排除</option>
        </select>
      </div>)}
      {!!turns.length && <details className="turn-memory">
        <summary>续聊记忆 · 管理已加载的 {turns.length} 轮问答</summary>
        <p>默认不带入旧问答。持续授权后，当前模型可在同一讨论中使用最近两轮原文及更早的本地摘录。只保存不会发送。可在「管理授权」撤回。</p>
        {turns.map(({ ids, title, seq }) =>
          <div className="stack" key={ids[0]}>
            <strong>第 {seq} 条 · {title}</strong>
            <div className="line">
              <label><input type="checkbox" checked={choices[ids[0]] === 'excluded'} onChange={e => {
                const value = e.target.checked ? 'excluded' : ''
                setChoices({ ...choices, [ids[0]]: value, [ids[1]]: value }); agree(false)
              }} /> 本次排除这轮</label>
              <TurnGrant token={token} model={model} ids={ids} />
            </div>
          </div>)}
      </details>}
      <More feed={profiles} /><More feed={notes} /><More feed={cards} />
      {missing && <button className="quiet" onClick={() => { setChoices({}); agree(false) }}>来源已变化，清空选择</button>}
    </div>
    {turns.length > 0 && scenario === 'discuss' && <small>续聊会同时使用已持续授权的问答。可展开「续聊记忆」排除本次不需要的内容。</small>}
    <label className="question-label">我的问题<textarea rows={4} placeholder={scene === 'recommend'
      ? '想读什么主题？可以补充读过的书和想解决的问题。' : '写下你读到的位置、困惑或想验证的判断…'} value={question} onChange={e => {
      setQuestion(e.target.value); agree(false); notify('')
    }} /></label>
    <label><input type="checkbox" disabled={!prompt || prompts.isError} checked={consent} onChange={e => agree(e.target.checked)} /> 仅授权本次问题和选中的文字（{selected.length} 项）</label>
    <div className="line">
      <button disabled={!question.trim() || !consent || missing || !!stream.active} onClick={() => prepare(true)}>发送问题</button>
      <button className="quiet" disabled={!question.trim() || !consent || missing} onClick={() => prepare(false)}>准备问题</button>
      <small>只准备时暂不发送。</small>
    </div>
    {!!selected.length && <details>
      <summary>单独管理持续授权</summary>
      <p>允许上述接收方在今后的文字伴读中使用选中的 {selected.length} 项，直到撤回。不包含问题。</p>
      <button className="quiet" disabled={missing} onClick={async () => {
        if (await write('/grants', { source_ids: selected, binding_id: model.binding_id })) notify('已保存持续授权。')
      }}>确认持续授权</button>
    </details>}
    {notice && <small role="status">{notice}</small>}
    {error && <small role="alert">{error}</small>}
  </fieldset>
}

function TurnGrant({ token, model, ids }: { token: string; model: Binding; ids: string[] }) {
  const [open, setOpen] = useState(false)
  const grants = useFeed<Grant>('/grants', open)
  const { busy, error, write } = useWrite(token, explain)
  const missing = ids.filter(id => !grants.items.some(g => g.source_id === id && g.binding_id === model.binding_id &&
    !g.only_run_id && !g.revoked_at && (!g.expires_at || Date.parse(g.expires_at) > Date.now())))
  if (!open) return <button className="quiet" onClick={() => setOpen(true)}>查看续聊授权</button>
  if (grants.isError) return <small role="alert">暂时无法核对授权。</small>
  if (!grants.isSuccess) return <small>正在核对授权…</small>
  if (!missing.length) return <small>已授权给 {model.alias} · {model.recipient}</small>
  if (grants.hasNextPage) return <More feed={grants} />
  return <>
    <button className="quiet" disabled={busy} onClick={() => write('/grants', { source_ids: missing, binding_id: model.binding_id })}>
      持续授权这轮问答给 {model.alias} · {model.recipient} · 第 {model.revision} 版
    </button>
    {error && <small role="alert">{error}</small>}
  </>
}

function Conversation({ token, readingId, thread, compare }: Scope & { thread: string; compare?: Comparison }) {
  const [grants, show] = useState(false)
  const stream = useDiscussion(token)
  const feed = useFeed<Message>('/threads/' + thread + '/messages')
  const models = useQuery({ queryKey: ['study', '/models'], queryFn: directory, retry: false })
  const chat = models.data?.filter(item => item.purpose === 'chat') ?? []
  const model = chat.find(item => item.personal_override) ?? chat.find(item => item.system_default)
  return <div className="conversation stack">
    <div className="exchanges stack">
      {feed.items.filter(m => m.speaker === 'reader').map(m => <div className="exchange" key={m.message_id}>
        <strong className="speaker">我的问题</strong>
        <div className="question-text">{m.body}</div>
        {m.ai_run_id && <Answer id={m.ai_run_id} token={token} stream={stream} />}
      </div>)}
      <More feed={feed} />
    </div>
    <div className="compose-column stack">
      {models.isSuccess && model?.enabled
        ? <Question messages={feed.items} key={model.binding_id} token={token} thread={thread} readingId={readingId} model={model} compare={compare} stream={stream} />
        : <small>请在「模型偏好」中确认可用的文字伴读接收方。</small>}
      <button className="quiet" aria-expanded={grants} onClick={() => show(!grants)}>管理授权</button>
      {grants && <Permissions token={token} models={models.data ?? []} />}
    </div>
  </div>
}

export default function Discussion({ token, readingId, compare }: Scope & { compare?: Comparison }) {
  const [open, toggle] = useState(false)
  const [thread, select] = useState('')
  const [panel, setPanel] = useState('')
  const list = useFeed<Thread>('/threads' + (readingId ? '?reading_id=' + readingId : ''), open)
  const { busy, write, error } = useWrite(token)
  async function create() {
    const result = await write<Thread>('/threads', readingId ? { scope: 'run', reading_id: readingId } : { scope: 'library' })
    if (result) select(result.value.thread_id)
  }
  return <section className="companion stack" data-open={open}>
    <div className="line">
      <button className="quiet" aria-expanded={open} onClick={() => toggle(!open)}>
        {compare ? '准备对照讨论' : readingId ? '本遍讨论' : '书房讨论'}
      </button>
      {open && <button className="quiet" disabled={busy} onClick={create}>新建讨论</button>}
    </div>
    {open && <>
      <div className="line companion-nav">
        {['画像与模板', '荐书记录'].map(name => <button key={name} className="quiet" aria-expanded={panel === name}
          onClick={() => setPanel(panel === name ? '' : name)}>{name}</button>)}
      </div>
      {panel === '画像与模板' && <Learning token={token} />}
      {panel === '荐书记录' && <Recommendations token={token} />}
      {error && <small role="alert">{error}</small>}
      {list.items.filter(t => t.scope === (readingId ? 'run' : 'library')).map(t =>
        <div className="line between" key={t.thread_id}>
          <small>{new Date(t.created_at).toLocaleString('zh-CN')}</small>
          <button className="quiet" disabled={thread === t.thread_id} onClick={() => select(t.thread_id)}>
            {thread === t.thread_id ? '当前讨论' : '打开讨论'}
          </button>
        </div>)}
      <More feed={list} />
      {thread && <Conversation key={thread} thread={thread} token={token} readingId={readingId} compare={compare} />}
    </>}
  </section>
}
