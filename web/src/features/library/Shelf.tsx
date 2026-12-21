import { HistorySearch } from '../knowledge/HistorySearch'
import { lazy, Suspense, useEffect, useState } from 'react'
import { messageFor } from '../../clients/http'
import { Preview } from '../reading/Uploads'
import { Today } from '../home/Today'
import { More, useFeed, useItem, useWrite } from '../reading/data'
import { Progress } from '../reading/Progress'
import { BookForm, Catalog, type Book, type Edition } from './BookForm'
import './shelf.css'

const Evidence = lazy(() => import('../knowledge/Knowledge').then(module => ({ default: module.Evidence })))
const BookProgress = lazy(() => import('../growth/BookProgress').then(module => ({ default: module.BookProgress })))
const Growth = lazy(() => import('../growth/Practice').then(module => ({ default: module.Growth })))
const Workspace = lazy(() => import('../reading/Workspace').then(module => ({ default: module.Workspace })))
const Discussion = lazy(() => import('../companion/SourcePicker'))
const Cards = lazy(() => import('../knowledge/Cards').then(module => ({ default: module.Cards })))

const filters = { all: '全部', reading: '在读', wanted: '想读', finished: '读完', paused: '暂停', archived: '已归档' }
const states = { reading: '在读', paused: '暂停', finished: '已读完', stopped: '已结束' }
type Run = {
  reading_id: string; run_no: number; state: keyof typeof states; goal?: string; edition_label?: string
  book_id: string; revision: string
}

function Cover({ book }: { book: Book }) {
  const [failed, setFailed] = useState<string>()
  return book.cover_asset_id && failed !== book.cover_asset_id
    ? <Preview className="cover" id={book.cover_asset_id} alt=""
        onError={() => setFailed(book.cover_asset_id)} />
    : <span aria-hidden="true" className={'cover cloth dye' + (book.title.codePointAt(0)! % 4)}>
      <span>{book.title}</span></span>
}

function Read({ token, run, archived, current, changes, onDraft, onCompared, canLeave }: {
  onCompared: () => void; onDraft: (value: boolean) => void; canLeave: () => boolean
  changes: ReturnType<typeof useWrite>
  token: string; run: Run; archived: boolean; current?: string
}) {
  const { write, busy } = changes
  const active = !archived && run.state === 'reading'
  function change(state: Run['state']) {
    if (!canLeave()) return
    return write('/readings/' + run.reading_id + '/state', { expected_revision: run.revision, state })
  }
  return <>
    <div className="line between run-heading">
      <div><h3>第 {run.run_no} 遍</h3>
        <small>{[states[run.state], run.edition_label, run.goal].filter(Boolean).join(' · ')}</small></div>
      <div className="line">
        {active && <>
          <button className="quiet" disabled={busy} onClick={() => change('paused')}>暂停阅读</button>
          <button disabled={busy} onClick={() => change('finished')}>读完本遍</button>
        </>}
        {run.state === 'paused' && !archived && (!current || current === run.reading_id
          ? <button disabled={busy} onClick={() => change('reading')}>继续阅读</button>
          : <small>先暂停正在读的那一遍，再继续本遍。</small>)}
        {!archived && ['reading', 'paused'].includes(run.state) &&
          <button className="quiet" disabled={busy} onClick={() => {
            if (window.confirm('结束本遍后不能继续记录进度，已有内容仍保留。确认结束？')) void change('stopped')
          }}>结束本遍</button>}
      </div>
    </div>
    <div className="reading-desk">
      <Suspense fallback={<small>正在打开笔记…</small>}>
        <Workspace rereading={run.run_no > 1} onCompared={onCompared} token={token} readingId={run.reading_id} archived={archived} active={active} onDraft={onDraft} />
      </Suspense>
      <Progress token={token} readingId={run.reading_id} active={active} />
    </div>
  </>
}

function BookView({ token, id, edition, edit, back }: {
  token: string; id: string; edition?: Edition; edit: (book: Book) => void; back: () => void
}) {
  const path = '/books/' + id
  const info = useItem<Book>(path)
  const runs = useFeed<Run>(path + '/readings')
  const changes = useWrite(token)
  const { busy, error, write } = changes
  const [compared, setCompared] = useState('')
  const [selected, setSelected] = useState('')
  const [draft, setDraft] = useState(false)
  const canLeave = () => !draft || window.confirm('还有未保存的笔记或图片，确定放弃并继续？')
  const [starting, setStarting] = useState<{ pauseId?: string }>()
  const [goal, setGoal] = useState('')
  const [choice, setChoice] = useState(edition)
  const [label, setLabel] = useState('')
  const book = info.data
  const active = book?.current_reading_id
  const target = selected || active || runs.items[0]?.reading_id
  const run = useItem<Run>('/readings/' + target, Boolean(target))
  const current = run.data?.book_id === id ? run.data : undefined

  async function start() {
    if (!canLeave()) return
    const result = await write<Run>(path + '/readings', {
      pause_reading_id: starting?.pauseId, goal: goal.trim() || book?.goal || undefined,
      edition_id: choice?.edition_id, edition_label: label.trim() || undefined,
    })
    if (result) {
      setSelected(result.value.reading_id)
      setStarting(undefined)
      setGoal('')
      setLabel('')
      setChoice(undefined)
    }
  }

  async function archive(book: Book) {
    if (!canLeave()) return
    await write(path, {
      expected_revision: book.revision, title: book.title, authors: book.authors ?? [],
      catalog_book_id: book.catalog_book_id ?? undefined, cover_asset_id: book.cover_asset_id ?? undefined,
      goal: book.goal ?? undefined, archived: !book.archived,
    }, 'PUT')
  }

  async function remove() {
    if (window.confirm('移除书籍及其关联的阅读记录？此操作无法撤销。') &&
        await write(path, undefined, 'DELETE')) back()
  }

  return <div className="stack">
    <div className="line between">
      <button className="quiet" onClick={() => canLeave() && back()}>返回书架</button>
      {book && <div className="line">
        <button className="quiet" disabled={busy} onClick={() => canLeave() && edit(book)}>编辑书籍</button>
        <button className="quiet" disabled={busy} onClick={() => archive(book)}>{book.archived ? '取消归档' : '归档'}</button>
        <button className="quiet danger" disabled={busy} onClick={remove}>移除书籍</button>
      </div>}
    </div>
    {info.isPending && <small>正在打开…</small>}
    {info.error && <small role="alert">{messageFor(info.error, '无法打开这本书，请返回书架。')}</small>}
    {book && <>
      <div className="book-head">
        <Cover book={book} />
        <div className="stack">
          <div><h2>{book.title}</h2><small>{book.authors?.join('、')}</small></div>
          {book.goal && <div>{book.goal}</div>}
          {!book.archived && runs.isSuccess && !starting && <div className="line">
            {runs.items.length
              ? <button className="quiet" disabled={busy} onClick={() => setStarting({ pauseId: active })}>再读一遍</button>
              : <button disabled={busy} onClick={start}>开始阅读</button>}
            {!runs.items.length && <button className="quiet" disabled={busy} onClick={() => setStarting({})}>指定版本和目标</button>}
          </div>}
        </div>
      </div>
      {current && (current.run_no === 1 || compared === target) &&
        <Suspense key={'progress-' + target} fallback={null}><BookProgress token={token} bookId={id} /></Suspense>}
      {starting && <form className="paper" onSubmit={e => { e.preventDefault(); void start() }}>
        <fieldset className="stack" disabled={busy}>
          <h3>{starting.pauseId ? '确认暂停正在读的这一遍，并开始新一遍？' : '开始新的阅读'}</h3>
          {book.catalog_book_id && <Catalog token={token} catalogId={book.catalog_book_id} select={item => {
            setChoice(item)
            setLabel([item.publisher, item.year, item.isbn13].filter(Boolean).join(' · '))
          }} />}
          <div className="pair">
            <label>版本说明<input value={label} placeholder={choice?.isbn13 ?? '选填'} onChange={e => setLabel(e.target.value)} /></label>
            <label>本遍目标<input value={goal} placeholder={book.goal || '选填'} onChange={e => setGoal(e.target.value)} /></label>
          </div>
          <div className="line"><button>{starting.pauseId ? '暂停并开始新一遍' : '确认开始'}</button>
            <button type="button" className="quiet" onClick={() => setStarting(undefined)}>取消</button></div>
        </fieldset>
      </form>}
      {error && <small role="alert">{error}</small>}
      <div className="line">
        {runs.items.length > 1 && <label>切换遍次
          <select value={target} onChange={e => {
            if (canLeave()) {
              setCompared('')
              setSelected(e.target.value)
            }
          }}>
            {runs.items.map(item => <option key={item.reading_id} value={item.reading_id}>
              第 {item.run_no} 遍 · {states[item.state]}
            </option>)}
          </select></label>}
        <More feed={runs} />
      </div>
      {run.error && <small role="alert">{messageFor(run.error)}</small>}
      {current && <Read key={current.reading_id} token={token} changes={changes} onDraft={setDraft} canLeave={canLeave}
        onCompared={() => setCompared(current.reading_id)} run={current} archived={book.archived} current={active} />}
    </>}
  </div>
}

function sourceHash() {
  return /^#source\/([a-f0-9-]{36})$/i.exec(location.hash)?.[1]
}

function fromHash() {
  return /^#book\/([a-f0-9-]{36})$/i.exec(window.location.hash)?.[1] ?? ''
}

export function Shelf({ token }: { token: string }) {
  const [knowledge, setKnowledge] = useState(false)
  const [growth, setGrowth] = useState<string>()
  const [filter, setFilter] = useState('all')
  const [source, setSource] = useState(sourceHash)
  const [id, setId] = useState(fromHash)
  const [editing, setEditing] = useState<Book | 'new'>()
  const [edition, setEdition] = useState<Edition>()
  const books = useFeed<Book>('/books?shelf=' + filter, !source && !id && !editing)
  useEffect(() => {
    function navigate() {
      if (id !== fromHash()) setEdition(undefined)
      setSource(sourceHash())
      setId(fromHash())
      setEditing(undefined)
    }
    window.addEventListener('hashchange', navigate)
    return () => window.removeEventListener('hashchange', navigate)
  }, [id])

  function open(book?: Book, selected?: Edition) {
    setEditing(undefined)
    setEdition(selected)
    const next = book?.book_id ?? ''
    setId(next)
    window.location.hash = next ? 'book/' + next : 'shelf'
  }

  return <section className="shelf" id="shelf" aria-label="我的书架">
    {source ? <article className="paper stack">
      <a href="#shelf">返回书架</a><h2>原始版本</h2>
      <Suspense fallback={null}><Evidence ids={[source]} /></Suspense>
    </article> : editing ? <BookForm token={token} book={editing === 'new' ? undefined : editing}
      saved={open} cancel={() => setEditing(undefined)} />
      : id ? <BookView key={id} id={id} token={token} edit={setEditing}
        edition={edition?.edition_id ? edition : undefined} back={() => open()} />
      : growth !== undefined ? <>
        <button className="quiet" onClick={() => setGrowth(undefined)}>返回书架</button>
        <Suspense fallback={<small>读取实践…</small>}><Growth token={token} focus={growth} /></Suspense>
      </> : knowledge ? <>
        <button className="quiet" onClick={() => setKnowledge(false)}>返回书架</button>
        <Suspense fallback={<small>正在打开知识库…</small>}><Cards token={token} /></Suspense>
      </> : <>
        <div className="line between">
          <h2>我的书架</h2>
          <div className="line">
            <button className="quiet" onClick={() => setKnowledge(true)}>知识库</button>
            <button className="quiet" onClick={() => setGrowth('')}>成长回顾</button>
            <button onClick={() => setEditing('new')}><span aria-hidden="true">＋</span>添加书籍</button>
          </div>
        </div>
        <HistorySearch token={token} />
        <Today follow={setGrowth} />
        <Suspense fallback={null}><Discussion token={token} /></Suspense>
        <nav className="line filters" aria-label="书架分类">
          {Object.entries(filters).map(([key, name]) => <button key={key} className="quiet"
            aria-pressed={key === filter} onClick={() => setFilter(key)}>{name}</button>)}
        </nav>
        {books.isSuccess && !books.items.length && <div className="paper empty">
          {filter === 'all' ? <><h3>从一本想读的书开始</h3><small>只填书名就能收藏，开始阅读后可以记下进度与想法。</small></>
            : <small>这一栏还没有书。</small>}
        </div>}
        <div className="volumes">
          {books.items.map(book => <article key={book.book_id} className="paper">
            <Cover book={book} />
            <div><h3><button className="title-link" onClick={() => open(book)}>{book.title}</button></h3>
              <small>{book.authors?.join('、')}</small>
              <span className="tag">{book.archived ? '已归档' : book.wanted ? '想读' : book.current_reading_id ? '在读' : '阅读记录'}</span>
            </div>
          </article>)}
        </div>
        <More feed={books} />
      </>}
  </section>
}
