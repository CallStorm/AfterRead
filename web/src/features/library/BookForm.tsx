import { useState } from 'react'
import { api, messageFor } from '../../clients/http'
import { Uploads, useUploads } from '../reading/Uploads'
import { useWrite } from '../reading/data'

export type Book = {
  book_id: string; title: string; authors?: string[]; catalog_book_id?: string; cover_asset_id?: string
  goal?: string; wanted: boolean; archived: boolean; current_reading_id?: string; revision: string
}
export type Edition = {
  catalog_book_id: string; edition_id: string; title: string; authors: string[]
  isbn13?: string; publisher?: string; year?: number
}

export function Catalog({ token, catalogId, select }: {
  token: string; catalogId?: string; select: (edition: Edition) => void
}) {
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<Edition[]>()
  const [next, setNext] = useState<string>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function search(cursor?: string) {
    setBusy(true)
    setError('')
    try {
      const page = await api<{ items: Edition[]; next_cursor?: string }>('/catalog/search', {
        method: 'POST', token, body: { query: query.trim(), cursor },
      })
      const hits = page.items.filter(row => !catalogId || catalogId === row.catalog_book_id)
      setResults([...(cursor ? results ?? [] : []), ...hits])
      setNext(page.next_cursor)
    } catch (err) {
      setError(messageFor(err, '书目暂时不可用，可直接手填。'))
    } finally { setBusy(false) }
  }

  return <details className="catalog">
    <summary>从书目查找版本</summary>
    <div className="line">
      <input value={query} placeholder="书名、作者或 ISBN" aria-label="搜索书目" disabled={busy}
        onChange={e => { setQuery(e.target.value); setResults(undefined); setNext(undefined) }}
        onKeyDown={e => {
          if (e.key !== 'Enter' || e.nativeEvent.isComposing) return
          e.preventDefault()
          if (query.trim()) void search()
        }} />
      <button type="button" disabled={!query.trim() || busy} onClick={() => search()}>查找</button>
    </div>
    {results?.map(item => <button key={item.edition_id} type="button" className="quiet"
      onClick={() => select(item)}>
      {[item.title, item.authors.join('、'), item.publisher, item.year, item.isbn13].filter(Boolean).join(' · ')}
    </button>)}
    {next && <button type="button" className="quiet" disabled={busy} onClick={() => search(next)}>更多版本</button>}
    {results?.length === 0 && !next && <small>未找到匹配版本，可手动填写。</small>}
    {error && <small role="alert">{error}</small>}
  </details>
}

export function BookForm({ token, book, saved, cancel }: {
  token: string; book?: Book; saved: (book: Book, edition?: Edition) => void; cancel: () => void
}) {
  const [title, setTitle] = useState(book?.title ?? '')
  const [authors, setAuthors] = useState(book?.authors?.join('、') ?? '')
  const [goal, setGoal] = useState(book?.goal ?? '')
  const [edition, setEdition] = useState<Edition>()
  const [catalogId, setCatalogId] = useState(book?.catalog_book_id)
  const uploads = useUploads(token, 'cover', book?.cover_asset_id ? [book.cover_asset_id] : [])
  const { write, error, busy } = useWrite(token)

  async function save() {
    const result = await write<Book>(book ? '/books/' + book.book_id : '/books', {
      title: title.trim(), authors: authors.split('、').map(s => s.trim()).filter(Boolean),
      catalog_book_id: catalogId, goal: goal.trim() || undefined, cover_asset_id: uploads.ids[0],
      archived: book?.archived, expected_revision: book?.revision,
    }, book ? 'PUT' : 'POST')
    if (result) {
      uploads.committed()
      saved(result.value, edition)
    }
  }

  return <form className="paper book-form" onSubmit={e => { e.preventDefault(); void save() }}>
    <fieldset disabled={busy} className="stack">
      <h2>{book ? '编辑书籍' : '添加书籍'}</h2>
      <Catalog token={token} select={item => {
        setTitle(item.title)
        setAuthors(item.authors.join('、'))
        setCatalogId(item.catalog_book_id)
        setEdition(item)
      }} />
      {catalogId && <div className="line"><small>已关联书目 {edition?.publisher}</small>
        <button type="button" className="quiet" onClick={() => {
          setCatalogId(undefined)
          setEdition(undefined)
        }}>解除关联</button></div>}
      <label>书名<input required autoFocus value={title} onChange={e => setTitle(e.target.value)} /></label>
      <label>作者<input placeholder="选填，多位作者用顿号分隔" value={authors} onChange={e => setAuthors(e.target.value)} /></label>
      <label>阅读目标<input placeholder="选填，想从这本书里找到什么？" value={goal} onChange={e => setGoal(e.target.value)} /></label>
      <Uploads uploads={uploads} cover disabled={busy} />
      {error && <small role="alert">{error}</small>}
      <div className="line">
        <button disabled={!title.trim() || uploads.busy || uploads.failed}>{book ? '保存修改' : '加入想读'}</button>
        <button type="button" className="quiet" onClick={cancel}>取消</button>
      </div>
    </fieldset>
  </form>
}
