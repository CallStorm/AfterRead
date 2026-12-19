import { useQuery } from '@tanstack/react-query'
import { api } from '../../clients/http'
import { useLaunchReview } from '../knowledge/Review'

type Agenda = { reviews: { card_id: string; due_at: string }[]; open_attempt_ids?: string[] }

export function Today() {
  const launch = useLaunchReview()
  const today = useQuery({
    queryKey: ['study', '/today'],
    queryFn: ({ signal }) => api<Agenda>('/today', { signal }),
    refetchInterval: 60000, retry: false,
  })
  const due = today.data?.reviews ?? []
  const open = today.data?.open_attempt_ids ?? []
  if (today.error) return <button className="quiet" onClick={() => today.refetch()}>重新读取今日计划</button>
  if (open.length) return <section className="today line between">
    <div>
      <h3>未完成的温习</h3>
      <small>作答或退出前，相关卡片暂时隐藏。</small>
    </div>
    <div className="line">{open.map((id, index) =>
      <button key={id} onClick={() => launch(id, 'resume')}>继续温习{open.length > 1 ? ' ' + (index + 1) : ''}</button>)}</div>
  </section>
  if (!due.length) return null
  return <section className="today line between">
    <div>
      <h3>今日温习</h3>
      <small>有 {due.length} 张卡片到期。先回想，再对照。</small>
    </div>
    <button onClick={() => launch(due[0].card_id, 'due')}>开始到期温习</button>
  </section>
}
