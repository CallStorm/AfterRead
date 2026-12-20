import { useState } from 'react'
import Discussion from '../companion/SourcePicker'
import type { JSONContent } from '@tiptap/core'
import { api, messageFor } from '../../clients/http'
import { DraftEditor } from '../knowledge/DraftEditor'
import { Evidence, Point, type Receipt, type Version } from '../knowledge/Knowledge'

type Comparison = {
  current_source_id: string; previous_source_ids: string[]; candidates: Version[]
}

export function Compare({ token, readingId, versionId, proposal, onCompared }: {
  token: string; readingId: string; versionId: string; proposal?: JSONContent; onCompared: () => void
}) {
  const [data, setData] = useState<Comparison>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [target, select] = useState<Version>()
  const [result, setResult] = useState<{ original: Version; receipt: Receipt }>()
  async function load() {
    setBusy(true)
    setError('')
    setData(undefined)
    select(undefined)
    try {
      setData(await api<Comparison>('/readings/' + readingId + '/comparisons', {
        token, method: 'POST', body: { initial_note_version_id: versionId },
      }))
      onCompared()
      setResult(undefined)
    } catch (e) {
      setError(messageFor(e))
    } finally {
      setBusy(false)
    }
  }
  return <section className="reading-comparison stack">
    <button className="quiet" disabled={busy} onClick={load}>{data ? '刷新对照' : '对照上次阅读'}</button>
    {error && <small role="alert">{error}</small>}
    {data && <>
      <div className="comparison">
        <section><h4>上次阅读</h4>
          {data.previous_source_ids.length ? <Evidence ids={data.previous_source_ids} /> : <small>没有可查看的笔记。</small>}
        </section>
        <section><h4>这次的独立判断</h4><Evidence ids={[data.current_source_id]} /></section>
      </div>
      <Discussion token={token} readingId={readingId} compare={{ initial: versionId,
        previous: [...data.previous_source_ids, ...data.candidates.map(card => card.source_id)] }} />
      {result ? <p role="status">{result.original.card_id === result.receipt.entity_id
        ? '原卡已修订至第 ' + result.receipt.version_no + ' 版，沿用原温习计划。'
        : '已另建第 1 版，未复制温习计划。原卡保留第 ' + result.original.version_no + ' 版。'}</p>
        : data.candidates.map(card => <section className="stack" key={card.version_id}>
          <small>原卡 · 基础版本 {card.version_no} · {new Date(card.confirmed_at).toLocaleString('zh-CN')}</small>
          <Point value={card} sources />
          <button onClick={() => select(card)}>以此卡修订</button>
        </section>)}
      {target && <DraftEditor token={token} readingId={readingId} original={target} proposal={proposal}
        sourceId={data.current_source_id} close={() => select(undefined)}
        onConfirmed={receipt => setResult({ original: target, receipt })} />}
    </>}
  </section>
}
