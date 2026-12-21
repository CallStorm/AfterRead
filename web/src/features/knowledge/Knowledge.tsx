import { useState } from 'react'
import type { JSONContent } from '@tiptap/core'
import { DocumentView } from '../../components/NoteEditor'
import { useItem } from '../reading/data'
import { imageUrl, Preview } from '../reading/Uploads'

export type Viewpoint = {
  title: string; doc: JSONContent; topics?: string[]; review_question?: string
  change_reason?: string; source_ids: string[]
}
export type Version = Viewpoint & {
  card_id: string; version_id: string; version_no: number; source_id: string
  reading_id?: string; confirmed_at: string
}
export type Card = {
  card_id: string; archived: boolean; current: Version
  schedule?: { state: 'active' | 'paused' | 'stopped'; next_due_at?: string; completed_count: number; revision: string }
}
export type Content = Viewpoint & { kind: 'knowledge' } & (
  { mode: 'create'; related_card_version_id?: string } |
  { mode: 'revise'; target_card_id: string; base_version_id: string }
)
export type Receipt = { entity_id: string; version_id: string; version_no: number }
export type Draft = {
  draft_id: string; reading_id?: string; revision: string; content?: Content; receipt?: Receipt
  state: 'pending' | 'deferred' | 'accepted' | 'invalid' | 'rejected'
}
type Source = {
  version_no?: number; created_at?: string
  kind: string; text?: string; location?: string; entity_id: string; basis_ids: string[]
}

function SourceItem({ id, trail = [] }: { id: string; trail?: string[] }) {
  const [expanded, expand] = useState(false)
  const result = useItem<Source>('/sources/' + id)
  const data = result.data
  if (result.error) return <small>出处已失效或暂时无法读取</small>
  if (!data) return <small>正在读取出处…</small>
  if (data.kind === 'asset') return <a href={imageUrl(data.entity_id)} target="_blank" rel="noreferrer">
    <Preview id={data.entity_id} alt="查看出处原图" />
  </a>
  const next = data.basis_ids.filter(key => key !== id && !trail.includes(key))
  return <blockquote>
    <small>{data.kind === 'note_version' ? '笔记原文' : data.kind === 'message' ? '讨论原文' :
      data.kind === 'profile_version' ? '学习画像' : data.kind === 'ocr_version' ? '图片文字' : '历史观点'} {data.location}
      {data.version_no && <> · 第 {data.version_no} 版</>}
      {data.created_at && <> · {new Date(data.created_at).toLocaleString('zh-CN')}</>}
      {location.hash !== '#source/' + id && <> · <a href={'#source/' + id} target="_blank" rel="noreferrer">打开原始版本</a></>}
    </small>
    {data.text && <div>{data.text}</div>}
    {!!next.length && data.kind !== 'note_version' &&
      <button type="button" className="quiet" aria-expanded={expanded}
        onClick={() => expand(!expanded)}>追溯本版依据</button>}
    {(expanded || data.kind === 'note_version') && <div className="line">{next.map(key =>
      <SourceItem key={key} id={key} trail={[...trail, id]} />)}</div>}
  </blockquote>
}

export function Evidence({ ids }: { ids: string[] }) {
  if (!ids.length) return null
  return <div className="evidence">{ids.map(id => <SourceItem key={id} id={id} />)}</div>
}

export function Point({ value, sources = false }: { value: Viewpoint; sources?: boolean }) {
  return <div className="point">
    <h3>{value.title}</h3>
    <DocumentView doc={value.doc} />
    {!!value.topics?.length && <div className="line">{value.topics.map(topic =>
      <span className="tag" key={topic}>{topic}</span>)}</div>}
    {value.review_question && <small>温习问题　{value.review_question}</small>}
    {value.change_reason && <small>修改原因　{value.change_reason}</small>}
    {sources && <Evidence ids={value.source_ids} />}
  </div>
}
