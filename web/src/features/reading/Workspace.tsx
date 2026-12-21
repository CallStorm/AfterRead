import { useEffect, useState } from 'react'
import type { JSONContent } from '@tiptap/core'
import { DocumentView, NoteEditor } from '../../components/NoteEditor'
import { useQueryClient } from '@tanstack/react-query'
import { Compare } from './Compare'
import { Recognition } from './Recognition'
import { HistorySearch, EmbeddingPermission } from '../knowledge/HistorySearch'
import Discussion from '../companion/SourcePicker'
import { Cards } from '../knowledge/Cards'
import { PlanButton } from '../growth/Practice'
import { DraftEditor } from '../knowledge/DraftEditor'
import { messageFor } from '../../clients/http'
import { More, useFeed, useItem, useWrite } from './data'
import { useUploads } from './Uploads'
import { withImages, snapshot, imageKeys } from '../../components/NoteImages'
import './workspace.css'

const kinds = { thought: '我的想法', excerpt: '原文摘录', question: '我的疑问', image: '图片书摘', initial: '独立判断' }
type Kind = keyof typeof kinds
type Note = {
  note_id: string; version_id: string; version_no: number; source_id: string; created_at: string
  kind: Kind; think_later: boolean; doc?: JSONContent; asset_ids?: string[]; location?: string
}
type Source = { searchable: boolean; cross_book: boolean; revision: string }
type Context = { token: string; readingId: string }

function textOf(node?: JSONContent): string {
  return node?.text ?? node?.content?.map(textOf).join('') ?? ''
}

// PostgreSQL JSONB can return object keys in a different order.
function documentKey(doc?: JSONContent) {
  return JSON.stringify(doc, (_, value) => value && typeof value === 'object' && !Array.isArray(value)
    ? Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]])) : value)
}

function Composer({ token, readingId, initial, finish, onSaved, onDirty }: Context & {
  initial?: Note; finish: () => void; onSaved: (note: Note) => void; onDirty: (value: boolean) => void
}) {
  const [base, setBase] = useState(initial)
  const [kind, setKind] = useState<Kind>(initial?.kind ?? 'thought')
  const [later, setLater] = useState(initial?.think_later ?? false)
  const [location, setLocation] = useState(initial?.location ?? '')
  const [original] = useState(() => withImages(initial?.doc, initial?.asset_ids))
  const [doc, setDoc] = useState(original)
  const [text, setText] = useState(textOf(initial?.doc))
  const uploads = useUploads(token, 'page', initial?.asset_ids)
  const keys = new Set(imageKeys(doc))
  const failed = uploads.rows.some(row => keys.has(row.key) && ['failed', 'cleanup'].includes(row.state))
  const ready = snapshot(doc, uploads.rows)
  const { busy, error, write } = useWrite(token)
  const hasText = Boolean(text.trim())
  const valid = hasText || (kind !== 'initial' && ready.ids.length > 0)
  const unchanged = base && JSON.stringify(base.asset_ids ?? []) === JSON.stringify(ready.ids)
    && documentKey(base.doc) === documentKey(ready.doc)
    && (base.location ?? '') === location.trim()

  useEffect(() => {
    const dirty = Boolean(hasText || location || keys.size || base)
    onDirty(dirty)
    if (!dirty || (unchanged && !failed)) return
    function warn(event: BeforeUnloadEvent) { event.preventDefault(); event.returnValue = true }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [hasText, location, keys.size, failed, base, unchanged, onDirty])

  async function submit() {
    if (!valid || uploads.busy || unchanged || busy) return
    const path = base ? '/notes/' + base.note_id + '/versions' : '/readings/' + readingId + '/notes'
    const saved = await write<Note>(path, {
      ...(base ? { base_version_id: base.version_id } : { kind, think_later: later }),
      doc: ready.doc, location: location.trim() || undefined,
      asset_ids: ready.ids.length ? ready.ids : undefined,
    })
    if (!saved) return
    uploads.committed()
    onSaved(saved.value)
    if (failed) setBase(saved.value)
    else finish()
  }

  return <form className="paper composer" onSubmit={e => { e.preventDefault(); void submit() }}>
    <fieldset disabled={busy} className="stack">
      <div className="line between">
        <h3>{base ? '修订笔记' : '随手记'}</h3>
        {base ? <span className="tag">{kinds[kind]} · 第 {base.version_no} 版</span> :
          <select aria-label="笔记类型" value={kind} onChange={e => setKind(e.target.value as Kind)}>
            {Object.entries(kinds).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
          </select>}
      </div>
      <NoteEditor disabled={busy} initial={original} uploads={uploads}
        change={(value, plain) => { setDoc(value); setText(plain) }} />
      <div className="line capture-fields">
        <input aria-label="笔记位置" placeholder="页码或章节（选填）" value={location}
          onChange={e => setLocation(e.target.value)} />
        {!base && <label><input type="checkbox" checked={later}
          onChange={e => setLater(e.target.checked)} /> 稍后思考</label>}
      </div>

      {kind === 'initial' && !hasText && <small>独立判断需要写下自己的想法。</small>}
      {failed && <small role="status">{base && unchanged
        ? '已保存可用内容。重试图片后保存修订，即可补到这条笔记。'
        : '失败的图片暂不保存。可以先保存正文和已上传的图片，随后重试。'}</small>}
      {error && <small role="alert">{error}</small>}
      <div className="line">
        <button disabled={!valid || uploads.busy || unchanged}>{base ? '保存修订' : '保存笔记'}</button>
        {base && <button type="button" className="quiet" onClick={finish}>结束编辑</button>}
        {!base && (hasText || location || keys.size > 0) &&
          <button type="button" className="quiet" onClick={() => {
            if (window.confirm('放弃未保存的内容？')) finish()
          }}>放弃草稿</button>}
      </div>
    </fieldset>
  </form>
}

function Visibility({ token, note }: { token: string; note: Note }) {
  const path = '/sources/' + note.source_id
  const source = useItem<Source>(path)
  const { busy, error, write } = useWrite(token)
  const value = source.data
  if (!value) return <small>{source.error ? messageFor(source.error, '来源不可用。') : '读取来源…'}</small>

  function update(searchable: boolean, cross_book: boolean) {
    return write(path + '/visibility', { expected_revision: value?.revision, searchable, cross_book }, 'PUT')
  }
  return <div className="source">
    <small>第 {note.version_no} 版 · 仅限本人</small>
    <div className="line">
      <label><input type="checkbox" checked={value.searchable} disabled={busy}
        onChange={e => update(e.target.checked, e.target.checked && value.cross_book)} /> 允许检索</label>
      <label><input type="checkbox" checked={value.cross_book} disabled={busy || !value.searchable}
        onChange={e => update(value.searchable, e.target.checked)} /> 允许跨书引用</label>
    </div>
    {value.searchable && <EmbeddingPermission token={token} id={note.source_id} />}
    {error && <small role="alert">{error}</small>}
  </div>
}

function Body({ note }: { note: Note }) {
  return <>
    {note.location && <small>{note.location}</small>}
    <DocumentView doc={withImages(note.doc, note.asset_ids) ?? {}} />
  </>
}

function History({ token, note }: { token: string; note: Note }) {
  const feed = useFeed<Note>('/notes/' + note.note_id + '/versions')
  return <div className="history">
    {feed.items.filter(item => item.version_id !== note.version_id).map(item =>
      <section key={item.version_id}>
        <strong>第 {item.version_no} 版</strong>
        <Body note={item} />
        <details><summary>本版出处与权限</summary><Visibility token={token} note={item} /></details>
      </section>)}
    <More feed={feed} />
  </div>
}

function Entry({ token, note, edit, editing, collect, compare }: {
  compare?: React.ReactNode
  collect: () => void
  token: string; note: Note; edit: (note: Note) => void; editing: boolean
}) {
  const [panel, setPanel] = useState('')
  const path = '/notes/' + note.note_id
  const detail = useItem<Note>(path, panel === 'source')
  const { busy, error, write } = useWrite(token)
  function toggle(name: string) { setPanel(panel === name ? '' : name) }
  return <article className="paper note">
    <div className="line between">
      <div className="line">
        <strong>{kinds[note.kind]}</strong>
        {note.think_later && <span className="tag">稍后思考</span>}
      </div>
      <div className="line">
        <small>{new Date(note.created_at).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' })}</small>
        <small>第 {note.version_no} 版</small>
      </div>
    </div>
    <Body note={note} />
    <div className="line note-actions">
      {!!note.asset_ids?.length && <button className="quiet" aria-expanded={panel === 'recognition'}
        onClick={() => toggle('recognition')}>识别图片</button>}
      <button className="quiet" onClick={collect}>整理为知识</button>
      <PlanButton token={token} source={note.source_id} />
      <button className="quiet" disabled={busy || editing} onClick={() => edit(note)}>编辑</button>
      <button className="quiet" disabled={busy} onClick={() => write(path + '/think-later',
        { enabled: !note.think_later }, 'PUT')}>{note.think_later ? '取消稍后思考' : '标记稍后思考'}</button>
      {note.version_no > 1 && <button className="quiet" aria-expanded={panel === 'history'}
        onClick={() => toggle('history')}>历史版本</button>}
      <button className="quiet" aria-expanded={panel === 'source'} onClick={() => toggle('source')}>出处与权限</button>
      <button className="quiet danger" disabled={busy || editing} onClick={() => {
        if (window.confirm('删除这条笔记和所有历史版本？')) void write(path, undefined, 'DELETE')
      }}>删除笔记</button>
    </div>
    {error && <small role="alert">{error}</small>}
    {compare}
    {panel === 'recognition' && note.asset_ids && <Recognition key={note.version_id} ids={note.asset_ids} token={token} />}
    {panel === 'history' && <History token={token} note={note} />}
    {panel === 'source' && (detail.data
      ? <Visibility key={detail.data.source_id} token={token} note={detail.data} />
      : <small>{detail.error ? messageFor(detail.error) : '读取中…'}</small>)}
  </article>
}

export function Workspace({ token, readingId, archived, active, onDraft, rereading, onCompared }: Context & {
  rereading: boolean; onCompared: () => void
  archived: boolean; active: boolean; onDraft: (value: boolean) => void
}) {
  const [later, setLater] = useState(false)
  const [base, setBase] = useState<Note>()
  const [generation, reset] = useState(0)
  const [dirty, setDirty] = useState(false)
  const [source, setSource] = useState('')
  const cache = useQueryClient()
  useEffect(() => {
    if (rereading) cache.removeQueries({ queryKey: ['study'], type: 'inactive' })
  }, [cache, rereading])
  const [showCards, setShowCards] = useState(false)
  useEffect(() => {
    onDraft(dirty)
    return () => onDraft(false)
  }, [dirty, onDraft])
  const feed = useFeed<Note>('/notes?reading_id=' + readingId + (later ? '&think_later=true' : ''))
  function start(note?: Note) {
    setBase(note)
    setDirty(false)
    reset(n => n + 1)
    if (note) document.getElementById('capture')?.scrollIntoView({ block: 'start' })
  }
  return <div className="stack journal" id="capture">
    {!archived && (active || base || dirty) && <Composer key={generation} token={token} readingId={readingId}
      initial={base} finish={() => start()} onDirty={setDirty} onSaved={value => {
        setDirty(true)
        if (!value.think_later) setLater(false)
      }} />}
    <div className="line between">
      <div className="line">
        <h3>本遍笔记</h3>
        <button className="quiet" aria-expanded={showCards} onClick={() => setShowCards(!showCards)}>本遍知识</button>
      </div>
      <label><input type="checkbox" checked={later} onChange={e => setLater(e.target.checked)} /> 只看稍后思考</label>
    </div>
    {rereading && <small>先保存一条「独立判断」，再从该笔记主动对照上次阅读。</small>}
    {showCards && <Cards token={token} readingId={readingId} />}
    <HistorySearch token={token} readingId={readingId} />
    <Discussion token={token} readingId={readingId} />
    {source && <DraftEditor token={token} sourceId={source} readingId={readingId} close={() => setSource('')} />}
    {feed.isSuccess && !feed.items.length && <small>{later ? '没有待思考的笔记。' : '这一遍还没有笔记。'}</small>}
    {feed.items.map(note => <Entry key={note.note_id} token={token} note={note}
      compare={rereading && note.kind === 'initial' && <Compare key={note.version_id} token={token}
        readingId={readingId} versionId={note.version_id} proposal={note.doc} onCompared={onCompared} />}
      editing={archived || Boolean(base) || dirty} edit={start} collect={() => setSource(note.source_id)} />)}
    <More feed={feed} />
  </div>
}
