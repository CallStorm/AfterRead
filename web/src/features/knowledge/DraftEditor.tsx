import { useEffect, useRef, useState } from 'react'
import type { JSONContent } from '@tiptap/core'
import { NoteEditor } from '../../components/NoteEditor'
import { useItem, useWrite } from '../reading/data'
import { Evidence, Point, type Card, type Content, type Draft, type Receipt, type Version } from './Knowledge'
import '../reading/workspace.css'
import './knowledge.css'

type Props = {
  proposal?: JSONContent; onConfirmed?: (receipt: Receipt) => void
  token: string; readingId?: string; sourceId?: string; original?: Version; draft?: Draft; close: () => void
}

function plain(doc?: JSONContent): string {
  return doc?.text ?? doc?.content?.map(plain).join('') ?? ''
}

export function DraftEditor({ token, readingId, sourceId, original, draft, proposal, onConfirmed, close }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [initial] = useState({ draft, original })
  const [saved, setSaved] = useState(initial.draft)
  const [preview, setPreview] = useState(Boolean(draft))
  const [receipt, setReceipt] = useState<Receipt>()
  const seed = initial.draft?.content ?? initial.original
  const revision = initial.draft?.content?.mode === 'revise' ? initial.draft.content : undefined
  const target = revision?.target_card_id ?? initial.original?.card_id
  const [base, setBase] = useState(revision?.base_version_id ?? original?.version_id)
  const [separate, setSeparate] = useState(!target)
  const [title, setTitle] = useState(seed?.title ?? '')
  const [doc, setDoc] = useState(proposal ?? seed?.doc)
  const [topics, setTopics] = useState(seed?.topics?.join('、') ?? '')
  const [question, setQuestion] = useState(seed?.review_question ?? '')
  const [reason, setReason] = useState(draft?.content?.change_reason ?? '')
  const [changed, setChanged] = useState(false)
  const path = '/cards/' + target
  const current = useItem<Card>(path, !!target)
  const before = useItem<Version>(path + '/versions/' + base, !!target && !!base)
  const { busy, write, error } = useWrite(token)
  const latest = current.data?.current
  const stale = !separate && latest && base !== latest.version_id
  const [ids, setIds] = useState(() => sourceId ? [sourceId] : seed?.source_ids ?? [])
  const blocked = !separate && (!latest || !before.data || stale || current.data?.archived)
  const [link, setLink] = useState(true)
  const related = draft?.content?.mode === 'create' ? draft.content.related_card_version_id : base

  useEffect(() => {
    const el = dialog.current!
    el.showModal()
    return () => el.close()
  }, [])

  function dismiss() {
    if (!busy && (!changed || window.confirm('尚有修改未保存，确定关闭？'))) close()
  }

  async function save() {
    if (!doc || !plain(doc).trim() || !title.trim() || blocked || busy) return
    const content: Content = {
      kind: 'knowledge', title: title.trim(), doc, source_ids: ids,
      topics: [...new Set(topics.split(/[，,、]/).map(t => t.trim()).filter(Boolean))],
      review_question: question.trim() || undefined, change_reason: reason.trim() || undefined,
      ...(separate ? { mode: 'create', related_card_version_id: link ? related : undefined } :
        { mode: 'revise', target_card_id: target!, base_version_id: base! }),
    }
    const result = saved
      ? await write<Draft>('/drafts/' + saved.draft_id, { expected_revision: saved.revision, content }, 'PUT')
      : await write<Draft>('/drafts', { reading_id: readingId, content })
    if (result) {
      setSaved(result.value)
      setChanged(false)
      setPreview(true)
    } else if (target) await current.refetch()
  }

  async function confirm() {
    if (!saved?.content || blocked || busy) return
    const result = await write<Receipt>('/drafts/' + saved.draft_id + '/confirm', {
      expected_revision: saved.revision, content: saved.content,
    })
    if (result) {
      setReceipt(result.value)
      onConfirmed?.(result.value)
    }
    else if (target) await current.refetch()
  }

  return <dialog className="draft-dialog" ref={dialog} aria-labelledby="draft-heading"
    onCancel={e => { e.preventDefault(); dismiss() }}>
    <div className="stack">
      <div className="line between">
        <h2 id="draft-heading">{receipt ? '已确认第 ' + receipt.version_no + ' 版' :
          preview ? '确认前核对' : target ? '整理新观点' : '知识草稿'}</h2>
        {!receipt && <button className="quiet" disabled={busy} onClick={dismiss}>{preview ? '稍后处理' : '关闭'}</button>}
      </div>
      {receipt ? <>
        <small>已写入知识库。可以在知识卡片中查看这一版和出处。</small>
        <button onClick={close}>完成</button>
      </> : <>
        {stale && <div className="stack conflict" role="alert">
          <strong>原卡已有第 {latest.version_no} 版。你的修改已保留，请先对照。</strong>
          <Point value={latest} />
          <div className="line">
            <button disabled={busy} onClick={() => {
              setBase(latest.version_id); setChanged(true); setPreview(false)
            }}>以第 {latest.version_no} 版为基础</button>
            <button className="quiet" disabled={busy} onClick={() => {
              setSeparate(true); setChanged(true); setPreview(false)
            }}>改为另建</button>
          </div>
        </div>}
        {target && !separate && (current.error || before.error || current.data?.archived) &&
          <small role="alert">原卡暂不可修订。请检查原卡是否已归档或删除。</small>}
        {preview && saved?.content ? <>
          <div className={before.data ? 'comparison' : ''}>
            {before.data && <section><small>原卡 · 第 {before.data.version_no} 版</small><Point value={before.data} /></section>}
            <section><small>{separate ? '新建卡片' : '本次修订'}</small><Point value={saved.content} sources /></section>
          </div>
          <div className="line">
            <button disabled={busy || !!blocked} onClick={confirm}>确认入库</button>
            <button className="quiet" disabled={busy} onClick={() => setPreview(false)}>继续编辑</button>
          </div>
        </> : <form onSubmit={e => { e.preventDefault(); void save() }}>
          <fieldset className="stack" disabled={busy} onChange={() => setChanged(true)}>
            {target && <div className="line">
              <label><input type="radio" name="mode" checked={!separate} onChange={() => setSeparate(false)} /> 修订原卡</label>
              <label><input type="radio" name="mode" checked={separate} onChange={() => setSeparate(true)} /> 另建相关卡片</label>
            </div>}
            {separate && related && <label><input type="checkbox" checked={link}
              onChange={e => setLink(e.target.checked)} /> 保留与原卡的关联</label>}
            {ids.map(id => <div key={id}>
              <Evidence ids={[id]} />
              <button type="button" className="quiet" onClick={() => {
                setIds(items => items.filter(item => item !== id))
                setChanged(true)
              }}>移除出处</button>
            </div>)}
            <label>卡片标题<input value={title} onChange={e => setTitle(e.target.value)} required placeholder="用一句话概括" /></label>
            <div><small>我的观点</small>
              <NoteEditor label="我的观点" initial={doc} disabled={busy}
                change={next => { setDoc(next); setChanged(true) }} />
            </div>
            <label>主题<input placeholder="选填，多个主题用顿号分隔" value={topics} onChange={e => setTopics(e.target.value)} /></label>
            <label>温习问题<input placeholder="下次想问自己什么？" value={question} onChange={e => setQuestion(e.target.value)} /></label>
            {target && <label>修改原因<input value={reason} onChange={e => setReason(e.target.value)} /></label>}
            <div className="line">
              <button disabled={!title.trim() || !plain(doc).trim() || !!blocked}>保存草稿</button>
              <small>保存后可核对，确认才会入库。</small>
            </div>
          </fieldset>
        </form>}
        {error && !stale && <small role="alert">{error}</small>}
      </>}
    </div>
  </dialog>
}
