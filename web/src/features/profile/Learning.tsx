import { useState } from 'react'
import { More, useFeed, useWrite } from '../reading/data'

export const scenes = { discuss: '讨论', guide: '导读', recommend: '荐书', organize: '整理', compare: '重读对照', review_feedback: '温习点评' }
export type Prompt = { scenario: keyof typeof scenes; revision: string; template: string; origin: string; prompt_version_id?: string }
const kinds = { goal: '阅读目标', background: '背景', preference: '偏好' }
type Idea = { kind: 'profile'; statement: string; category: keyof typeof kinds; applicable_scope?: string; source_ids: string[]; base_profile_version_id?: string }
export type Item = { item_id: string; version_id: string; source_id: string; content: Idea; disabled: boolean; version_no: number }
export type Observation = { draft_id: string; revision: string; state: string; content: Idea }

export function describe(c: Idea) {
  return kinds[c.category] + ' · ' + c.statement + (c.applicable_scope ? '（' + c.applicable_scope + '）' : '')
}

function Evidence({ idea }: { idea: Idea }) {
  return <div className="line">{idea.source_ids.map((id, i) =>
    <a key={id} href={'#source/' + id} target="_blank" rel="noreferrer">查看依据 {i + 1}</a>)}</div>
}

export function Review({ draft, token }: { draft: Observation; token: string }) {
  const { write, busy, error } = useWrite(token)
  const path = '/drafts/' + draft.draft_id
  const [statement, change] = useState(draft.content.statement)
  const expected_revision = draft.revision
  const deferred = draft.state === 'deferred'
  return <fieldset className="stack" disabled={busy}>
    <legend>{deferred ? '稍后处理' : '待确认'} · {kinds[draft.content.category]}</legend>
    <label>核对画像<textarea value={statement} onChange={e => change(e.target.value)} /></label>
    {draft.content.applicable_scope && <small>适用范围 · {draft.content.applicable_scope}</small>}
    <Evidence idea={draft.content} />
    <div className="line">
      {!deferred && <button disabled={!statement.trim()} onClick={() => write(path + '/confirm', {
        expected_revision, content: { ...draft.content, statement: statement.trim() },
      })}>确认画像</button>}
      <button className="quiet" onClick={() => write(path + '/state', { expected_revision, state: deferred ? 'pending' : 'deferred' })}>
        {deferred ? '重新审阅' : '稍后处理'}</button>
      <button className="quiet" onClick={() => write(path + '/state', { expected_revision, state: 'rejected' })}>拒绝画像</button>
    </div>
    {error && <small role="alert">{error}</small>}
  </fieldset>
}

function History({ path }: { path: string }) {
  const versions = useFeed<Item>(path + '/versions')
  return <>{versions.items.map(v => <div key={v.version_id}>
    第 {v.version_no} 版 · {describe(v.content)}<Evidence idea={v.content} />
  </div>)}<More feed={versions} /></>
}

function Editor({ token, item, close }: { token: string; item?: Item; close?: () => void }) {
  const { write, busy, error } = useWrite(token)
  return <form className="stack profile-form" onSubmit={async e => {
    e.preventDefault()
    const form = e.currentTarget
    const data = Object.fromEntries(new FormData(form))
    const content = { kind: 'profile', category: data.category, statement: String(data.statement).trim(),
      applicable_scope: String(data.scope).trim() || undefined, source_ids: item?.content.source_ids ?? [],
      base_profile_version_id: item?.version_id }
    if (await write('/drafts', { content })) { form.reset(); close?.() }
  }}>
    <label>画像类别<select name="category" defaultValue={item?.content.category ?? 'goal'}>
      {Object.entries(kinds).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
    </select></label>
    <label>画像内容<textarea name="statement" required defaultValue={item?.content.statement}
      placeholder="例如，想从历史小说里学习团队协作" /></label>
    <label>适用范围（选填）<input name="scope" defaultValue={item?.content.applicable_scope} /></label>
    <button disabled={busy}>保存画像草稿</button>
    {error && <small role="alert">{error}</small>}
  </form>
}

function Entry({ item, token }: { item: Item; token: string }) {
  const [mode, set] = useState('')
  const { write, busy, error } = useWrite(token)
  const path = '/profile/' + item.item_id
  return <article className="stack">
    <strong>{describe(item.content)}</strong>
    <small>第 {item.version_no} 版 · {item.disabled ? '已停用' : '可选用'}</small>
    <div className="line">
      <button className="quiet" disabled={busy} onClick={() => write(path + '/status', {
        base_version_id: item.version_id, disabled: !item.disabled }, 'PUT')}>{item.disabled ? '恢复使用' : '停用画像'}</button>
      {['修订', '查看版本', '删除画像'].map(name => <button key={name} className="quiet"
        aria-expanded={mode === name} onClick={() => set(mode === name ? '' : name)}>{name}</button>)}
    </div>
    {mode === '修订' && <Editor item={item} token={token} close={() => set('')} />}
    {mode === '查看版本' && <History path={path} />}
    {mode === '删除画像' && <><small>将清除全部版本、关联的模型回答及荐书记录，已加入书架的书会保留。</small>
      <button disabled={busy} onClick={() => write(path, undefined, 'DELETE')}>确认删除全部版本</button></>}
    {error && <small role="alert">{error}</small>}
  </article>
}

function Template({ prompt, token }: { prompt: Prompt; token: string }) {
  const { write, busy, error } = useWrite(token)
  const [text, set] = useState(prompt.template)
  const body = { scenario: prompt.scenario, expected_revision: prompt.revision }
  return <details><summary>{scenes[prompt.scenario]} · {prompt.origin === 'system' ? '系统模板' : '个人模板'}</summary>
    <label>提示词<textarea rows={3} value={text} onChange={e => set(e.target.value)} /></label>
    <div className="line">
      <button disabled={busy || !text.trim()} onClick={() => write('/prompts', { ...body, template: text })}>保存模板</button>
      {prompt.origin === 'personal' && <button className="quiet" disabled={busy}
        onClick={() => write('/prompts/reset', body)}>恢复系统模板</button>}
    </div>{error && <small role="alert">{error}</small>}
  </details>
}

export function Learning({ token }: { token: string }) {
  const items = useFeed<Item>('/profile')
  const pending = useFeed<Observation>('/drafts?state=pending')
  const deferred = useFeed<Observation>('/drafts?state=deferred')
  const prompts = useFeed<Prompt>('/prompts')
  return <div className="stack learning">
    <strong>学习画像</strong>
    <small>确认后仍需在讨论中主动选用。保存草稿不会发送给模型。</small>
    <Editor token={token} />
    {[pending, deferred].map((feed, i) => <div className="stack" key={i}>
      {feed.items.map(d => d.content?.kind === 'profile' && <Review key={d.revision} token={token} draft={d} />)}
      <More feed={feed} />
    </div>)}
    {items.items.map(item => <Entry key={item.version_id} item={item} token={token} />)}
    <More feed={items} />
    <strong>场景模板</strong>
    <small>更改只影响新问题，不会改写已准备的问题或旧回答。</small>
    {prompts.items.map(p => <Template prompt={p} token={token} key={p.scenario + p.revision} />)}
    <More feed={prompts} />
  </div>
}
