import { useEffect, useRef, useState } from 'react'
import type { JSONContent } from '@tiptap/core'
import { Evidence, type Card } from '../knowledge/Knowledge'
import { More, useFeed, useWrite } from '../reading/data'
import '../knowledge/knowledge.css'

type Content = {
  kind: 'practice'; plan: string; expected_result?: string; next_followup_at?: string; source_ids: string[]
}
export type Draft = { draft_id: string; revision: string; content: Content }
type Note = { source_id: string; doc?: JSONContent; location?: string; created_at: string }

export function local(value?: string) {
  const date = value ? new Date(value) : new Date()
  return new Date(+date - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}

function excerpt(node?: JSONContent): string {
  return node?.text ?? node?.content?.map(excerpt).join('') ?? ''
}

export function Picker({ ids, change }: { ids: string[]; change: (ids: string[]) => void }) {
  const [open, setOpen] = useState(false)
  const notes = useFeed<Note>('/notes', open)
  const cards = useFeed<Card>('/cards', open)
  function option(id: string, label: string) {
    return <label key={id}><input type="checkbox" checked={ids.includes(id)}
      onChange={e => change(e.target.checked ? [...ids, id] : ids.filter(item => item !== id))} /> {label}</label>
  }
  return <div className="basis">
    {ids.map(id => <div key={id}>
      <Evidence ids={[id]} />
      <button type="button" className="quiet" onClick={() => change(ids.filter(item => item !== id))}>移除依据</button>
    </div>)}
    <button type="button" className="quiet" aria-expanded={open} onClick={() => setOpen(!open)}>添加依据</button>
    {open && <div className="picker stack">
      <strong>笔记</strong>
      {notes.items.map(n => option(n.source_id, [n.location, excerpt(n.doc).slice(0, 80) || '图片书摘',
        new Date(n.created_at).toLocaleDateString('zh-CN')].filter(Boolean).join(' · ')))}
      <More feed={notes} />
      <strong>知识卡片</strong>
      {cards.items.map(c => option(c.current.source_id, c.current.title + ' · 第 ' + c.current.version_no + ' 版'))}
      <More feed={cards} />
    </div>}
  </div>
}

export function Plan({ token, source, initial, close }: {
  token: string; source?: string; initial?: Draft; close: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [draft, saveDraft] = useState(initial)
  const [edit, setEdit] = useState(!initial)
  const [done, setDone] = useState(false)
  const [plan, setPlan] = useState(initial?.content.plan ?? '')
  const [expected, setExpected] = useState(initial?.content.expected_result ?? '')
  const [due, setDue] = useState(initial?.content.next_followup_at ? local(initial.content.next_followup_at) : '')
  const [ids, setIds] = useState(initial?.content.source_ids ?? (source ? [source] : []))
  const { write, busy, error } = useWrite(token)
  useEffect(() => {
    const el = dialog.current!
    el.showModal()
    return () => el.close()
  }, [])

  function dismiss() {
    if (!busy && (!edit || !plan.trim() || window.confirm('放弃未保存的修改？'))) close()
  }

  async function save() {
    const content: Content = {
      kind: 'practice', plan: plan.trim(), expected_result: expected.trim() || undefined,
      next_followup_at: due ? new Date(due).toISOString() : undefined, source_ids: ids,
    }
    const result = draft ? await write<Draft>('/drafts/' + draft.draft_id,
      { content, expected_revision: draft.revision }, 'PUT') : await write<Draft>('/drafts', { content })
    if (result) {
      saveDraft(result.value)
      setEdit(false)
    }
  }

  async function accept() {
    if (draft && await write('/drafts/' + draft.draft_id + '/confirm',
      { content: draft.content, expected_revision: draft.revision })) setDone(true)
  }

  return <dialog className="draft-dialog growth" ref={dialog} aria-label="实践计划"
    onCancel={e => { e.preventDefault(); dismiss() }}>
    <div className="stack">
      <div className="line between">
        <h2>{done ? '已加入成长回顾' : edit ? '制定实践' : '核对实践计划'}</h2>
        {!done && <button className="quiet" disabled={busy} onClick={dismiss}>{edit ? '关闭' : '稍后处理'}</button>}
      </div>
      {done ? <button onClick={close}>完成</button> : edit ?
        <form onSubmit={e => { e.preventDefault(); void save() }}>
          <fieldset className="stack" disabled={busy}>
            <label>实践计划<textarea required value={plan} onChange={e => setPlan(e.target.value)}
              placeholder="我准备在什么场景试一次？" /></label>
            <label>预期结果<input value={expected} onChange={e => setExpected(e.target.value)} placeholder="选填" /></label>
            <label>下次回访<input type="datetime-local" value={due} onChange={e => setDue(e.target.value)} /></label>
            <small>至少选择一条依据，可关联其他书的笔记与知识卡。</small>
            <Picker ids={ids} change={setIds} />
            <button disabled={!plan.trim() || !ids.length}>保存实践草稿</button>
          </fieldset>
        </form> : <>
          <h3>{plan}</h3>
          {expected && <div>预期结果　{expected}</div>}
          {due && <small>下次回访　{due.replace('T', ' ')}</small>}
          <Evidence ids={ids} />
          <div className="line">
            <button disabled={busy} onClick={accept}>确认实践</button>
            <button className="quiet" disabled={busy} onClick={() => setEdit(true)}>继续编辑</button>
          </div>
        </>}
      {error && <small role="alert">{error}</small>}
    </div>
  </dialog>
}
