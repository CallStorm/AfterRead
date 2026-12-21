import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { directory } from '../settings/ModelPreferences'
import { api } from '../../clients/http'
import { useWrite } from '../reading/data'

const stages = { prepare: '核对材料', lookup: '补查材料', answer: '生成回答（含补查）' }
const ratings = { helpful: '有帮助', source_error: '出处有误', irrelevant: '答非所问', spoiler: '有剧透' }
type Step = {
  binding_id: string; stage: keyof typeof stages; elapsed_ms: number; in_tokens?: number; out_tokens?: number
  candidate_count?: number; selected_count?: number; truncated?: boolean; error_code?: string
}
type Details = {
  used_source_ids: string[]; citations: { source_id: string; location?: string }[]
  diagnostics: 'available' | 'expired' | 'missing'; steps?: Step[]
}

const scenarios = { recommend: '荐书', guide: '导读', discuss: '讨论', organize: '整理', compare: '对照', review_feedback: '温习反馈' }
export type Scenario = keyof typeof scenarios

const kinds: Record<string, string> = {
  note_version: '笔记', message: '讨论', profile_version: '画像', ocr_version: '图片文字',
  card_version: '知识卡', practice_event: '实践', attempt: '温习',
}

function Basis({ id, quote, index }: { id: string; quote?: string; index: number }) {
  const { data, isError } = useQuery({
    queryKey: ['study', 'answer-source', id, quote], gcTime: 0, retry: false,
    queryFn: async ({ signal }) => {
      const source = await api<{ kind: string; text?: string }>('/sources/' + id, { signal })
      const range = quote?.match(/^第 (\d+)–(\d+) 字$/)
      const start = range ? Number(range[1]) - 1 : 0
      const end = range ? Number(range[2]) : Infinity
      const chars = Array.from(source.text ?? '')
      let preview = chars.slice(start, Math.min(start + 55, end)).join('')
      if (source.kind === 'profile_version' && !range) {
        preview = preview.replace(/^goal · /, '目标 · ').replace(/^preference · /, '偏好 · ').replace(/^background · /, '背景 · ')
      }
      return { kind: kinds[source.kind] ?? '材料', preview: preview + (Math.min(chars.length, end) > start + 55 ? '…' : '') }
    },
  })
  if (isError) return <small>材料 {index} 暂不可查看</small>
  return <a href={'#source/' + id} target="_blank" rel="noreferrer">
    <small>{quote !== undefined ? '引用' : '参考'} · {data?.kind ?? '材料'} {index} {quote}</small>
    <span>{data?.preview || '查看原文'}</span>
  </a>
}

export function AnswerDetails({ id, token, complete, scenario }: {
  id: string; token: string; complete: boolean; scenario: Scenario
}) {
  const [open, toggle] = useState(false)
  const [saved, setSaved] = useState('')
  const { write, busy, error } = useWrite(token)
  const path = '/messages/' + id
  const result = useQuery({
    queryKey: ['study', path + '/details'],
    queryFn: ({ signal }) => api<Details>(path + '/details', { signal }),
    enabled: open, gcTime: 0, retry: false,
  })
  const data = result.data
  const models = useQuery({ queryKey: ['study', '/models'], queryFn: directory, enabled: open, retry: false })
  const model = models.data?.find(item => item.binding_id === data?.steps?.[0]?.binding_id)
  return <div className="stack answer-details">
    <button className="quiet" aria-expanded={open} onClick={() => toggle(!open)}>回答详情</button>
    {open && <>
      {result.isFetching ? <small>正在核对依据…</small> : result.isError || !data
        ? <button className="quiet" onClick={() => void result.refetch()}>重新加载详情</button>
        : <>
          <strong>回答依据</strong>
          {data.used_source_ids.length === 0 && <small>暂无可查看的依据</small>}
          <div className="answer-basis">{data.used_source_ids.map((sid, i) => {
            const citation = data.citations.find(c => c.source_id === sid)
            return <Basis key={sid} id={sid} index={i + 1} quote={citation && (citation.location ?? '')} />
          })}</div>
          <strong>运行诊断</strong>
          <small>{scenarios[scenario]}{model && ' · ' + model.alias}</small>
          {data.diagnostics !== 'available' && <small>{data.diagnostics === 'expired'
            ? '诊断已过期（仅保留七天）' : '暂无诊断数据'}</small>}
          {data.steps?.map((step, i) => <small key={i}>
            {stages[step.stage]} · {step.elapsed_ms} 毫秒
            {step.candidate_count != null && <> · 候选 {step.candidate_count}，选用 {step.selected_count}</>}
            {step.truncated && ' · 已裁剪'}
            {step.in_tokens != null && <> · 输入 {step.in_tokens}，输出 {step.out_tokens} tokens</>}
            {step.stage === 'answer' && step.in_tokens == null && ' · 用量未返回'}
            {step.error_code && ' · ' + step.error_code}
          </small>)}
        </>}
      {complete && <>
        <strong>这条回答怎么样？</strong>
        <div className="line">{Object.entries(ratings).map(([category, label]) =>
          <button key={category} className="quiet" disabled={busy} onClick={async () => {
            if (await write(path + '/feedback', { category }, 'PUT')) setSaved(label)
          }}>{label}</button>)}</div>
        {error ? <small role="alert">{error}</small> : saved && <small role="status">已记录反馈 · {saved}</small>}
      </>}
    </>}
  </div>
}
