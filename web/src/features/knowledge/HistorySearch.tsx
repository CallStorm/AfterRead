import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../clients/http'
import { useFeed, useWrite } from '../reading/data'
import { directory } from '../settings/ModelPreferences'
import './search.css'

const modes = { bm25: '关键词', exact: '精确查找', hybrid: '混合检索' }
type Mode = keyof typeof modes
type Hit = { source_id: string; kind: string; snippet: string; reading_id?: string }
type Results = { items: Hit[]; applied: Mode; degraded_reason?: string; next_cursor?: string; total?: number }
type Props = { token: string; readingId?: string }
const kinds: Record<string, string> = {
  note_version: '笔记', message: '讨论', profile_version: '画像', ocr_version: '图片文字',
  card_version: '知识卡', practice_event: '实践', attempt: '温习',
}

export function useEmbedding(enabled = true) {
  const models = useQuery({ queryKey: ['study', '/models'], queryFn: directory, enabled, retry: false })
  const choices = models.data?.filter(m => m.purpose === 'embedding') ?? []
  const selected = choices.find(m => m.personal_override) ?? choices.find(m => m.system_default)
  return selected?.enabled ? selected : undefined
}

export function EmbeddingPermission({ token, id }: { token: string; id: string }) {
  const model = useEmbedding()
  const grants = useFeed<{ binding_id: string; grant_id: string; only_run_id?: string; revoked_at?: string; expires_at?: string }>(
    '/grants?source_id=' + id, !!model)
  const { busy, write, error } = useWrite(token)
  if (!model) return <small>目前只做本地检索。可在「模型偏好」选择嵌入模型。</small>
  const current = grants.items.filter(g => !g.only_run_id && g.binding_id === model.binding_id &&
    !g.revoked_at && (!g.expires_at || Date.parse(g.expires_at) > Date.now()))
  return <div className="stack">
    <small>嵌入模型 · {model.alias} · {model.recipient} · 第 {model.revision} 版。只授权本版笔记文字，重建时发送，不含图片。</small>
    {current.map(g => <button key={g.grant_id} className="quiet" disabled={busy}
      onClick={() => write('/grants/' + g.grant_id, undefined, 'DELETE')}>撤回嵌入授权</button>)}
    {grants.isSuccess && !current.length && <button className="quiet" disabled={busy}
      onClick={() => write('/grants', { binding_id: model.binding_id, source_ids: [id] })}>持续授权本版用于嵌入</button>}
    {grants.hasNextPage && <button className="quiet" onClick={() => grants.fetchNextPage()}>更多授权记录</button>}
    {(error || grants.isError) && <small role="alert">{error || '读取授权失败'}</small>}
  </div>
}

function Finder({ token, readingId }: Props) {
  const [mode, choose] = useState<Mode>('bm25')
  const [query, set] = useState('')
  const [approved, approve] = useState('')
  const [result, show] = useState<Results>()
  const [busy, wait] = useState(false)
  const [error, fail] = useState('')
  const [notice, notify] = useState('')
  const model = useEmbedding()
  const { write, busy: rebuilding, error: rebuildError } = useWrite(token)
  const hybrid = mode === 'hybrid'
  function clear() { show(undefined); fail(''); approve('') }
  const cache = useQueryClient()
  const revision = useRef(0)
  useEffect(() => cache.getQueryCache().subscribe(event => {
    if (event.type === 'updated' && event.action.type === 'invalidate' && event.query.queryKey[0] === 'study') {
      revision.current++
      show(undefined)
      approve('')
    }
  }), [cache])
  async function find(cursor?: string) {
    const current = revision.current
    if (!query.trim() || busy || (hybrid && (!model || approved !== model.binding_id))) return
    wait(true); fail(''); approve('')
    try {
      const page = await api<Results>('/search', { method: 'POST', key: crypto.randomUUID(), token,
        body: { mode, query: query.trim(), reading_id: readingId, cursor,
          ...(hybrid && { consent: 'once', embedding_binding_id: model?.binding_id }) } })
      if (current === revision.current) show(page)
    } catch (err) {
      show(undefined)
      fail(err instanceof ApiError && err.status === 503 ? '内容索引暂不可用，请切换到精确查找。' : '未能查找，请核对权限后重试。')
    } finally { wait(false) }
  }
  async function rebuild(useModel: boolean) {
    notify('')
    if (await write('/index-rebuilds', { mode: useModel ? 'hybrid' : 'text_only',
      scope: 'authorized_sources', binding_id: useModel ? model?.binding_id : undefined })) {
      notify('已提交重建，可在任务中心查看进度。')
      clear()
    }
  }
  return <div className="stack finder">
    <form onSubmit={e => { e.preventDefault(); void find() }}>
      <fieldset disabled={busy} className="stack">
        <div className="line">{(Object.keys(modes) as Mode[]).map(m =>
          <button className="quiet" key={m} type="button" aria-pressed={mode === m}
            onClick={() => { clear(); choose(m) }}>{modes[m]}</button>)}</div>
        <small>{mode === 'exact' ? '按连续原文、日期（如 2026-12-01）或来源编号查找，最早的在前。' :
          hybrid ? '在关键词结果中融合已授权的语义匹配。未建好或模型不可用时仅查关键词。' : '关键词只在本地检索，不发送给模型。'}
          在笔记「出处与权限」中开启「允许检索」。</small>
        {hybrid && (model ? <label><input type="checkbox" checked={approved === model.binding_id}
          onChange={e => approve(e.target.checked ? model.binding_id : '')} /> 仅本次发送查询文字给 {model.alias} · {model.recipient} · 第 {model.revision} 版</label>
          : <small>请先在模型偏好选择嵌入模型。</small>)}
        <div className="search-input"><input aria-label="查找内容" value={query} placeholder="例如，荔枝运输"
          onChange={e => { clear(); set(e.target.value) }} />
          <button disabled={!query.trim() || (hybrid && (!model || approved !== model.binding_id))}>{busy ? '查找中…' : '查找'}</button></div>
      </fieldset>
    </form>
    {error && <small role="alert">{error}</small>}
    {result && <div className="stack" aria-live="polite">
      <small>{modes[result.applied]} · {result.total == null ? '本页 ' + result.items.length : '共 ' + result.total} 条
        {result.degraded_reason && ' · 本次仅使用本地关键词'}</small>
      {result.items.map(hit => <a className="history-hit" key={hit.source_id} target="_blank" rel="noreferrer"
        href={'#source/' + hit.source_id}><small>{kinds[hit.kind] ?? '材料'} · 打开原文 ↗</small>{hit.snippet}</a>)}
      {result.next_cursor && <button className="quiet" disabled={busy || (hybrid && approved !== model?.binding_id)}
        onClick={() => find(result.next_cursor)}>下一页{hybrid && '（需再次授权）'}</button>}
    </div>}
    {!readingId && <details><summary>管理个人索引</summary>
      <p>仅全文重建会替换当前混合索引，不外发文字。混合重建仅发送已对相应模型持续授权的材料，可能产生费用。</p>
      <div className="line"><button className="quiet" disabled={rebuilding} onClick={() => rebuild(false)}>重建本地全文索引</button>
        {model && <button disabled={rebuilding} onClick={() => {
          if (window.confirm('确认发送已授权的材料给 ' + model.alias + ' · ' + model.recipient + ' 第 ' + model.revision + ' 版？')) void rebuild(true)
        }}>用 {model.alias} 重建混合索引</button>}</div>
      {(notice || rebuildError) && <small role="status">{notice || rebuildError}</small>}
    </details>}
  </div>
}

export function HistorySearch(props: Props) {
  const [open, toggle] = useState(false)
  return <section className="history-search">
    <button className="quiet" aria-expanded={open} onClick={() => toggle(!open)}>{props.readingId ? '查找本遍记录' : '查找阅读历史'}</button>
    {open && <Finder {...props} key={props.readingId} />}
  </section>
}
