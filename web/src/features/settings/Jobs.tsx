import { useEffect, useState } from 'react'
import { messageFor } from '../../clients/http'
import { More, useFeed, useItem, useWrite } from '../reading/data'
import './jobs.css'

const kinds = {
  recognition: '识别图片', thumbnail: '生成缩略图', summary: '生成摘要', index: '更新索引',
  rebuild: '重建索引', export: '导出资料', cleanup: '清理图片',
}
const states = {
  queued: '排队中', running: '处理中', pausing: '正在暂停', paused: '已暂停',
  done: '已完成', failed: '失败', unknown: '结果待核实', cancelled: '已取消',
}
const actions = {
  pause: '暂停任务', resume: '继续任务', cancel: '取消任务',
  retry_local: '重新尝试', retry_confirmed: '确认重新提交',
}
type Action = keyof typeof actions
type Job = {
  job_id: string; kind: keyof typeof kinds; state: keyof typeof states
  done_count: number; total_count?: number; allowed_actions: Action[]
  result_source_id?: string; error_code?: string
}

function active(job: Job) {
  return ['queued', 'running', 'pausing'].includes(job.state)
}

function Row({ job, token, updated }: { job: Job; token: string; updated: number }) {
  const path = '/jobs/' + job.job_id
  const [expanded, setExpanded] = useState(false)
  const detail = useItem<Job>(path, expanded)
  const { busy, write, error } = useWrite(token)
  const current = expanded && detail.data && detail.dataUpdatedAt > updated ? detail.data : job
  const { state, total_count: total, done_count: done } = current
  const amount = total == null ? String(done) : done + ' / ' + total

  async function control(action: Action) {
    if (action === 'cancel' && !window.confirm('确定取消任务？已经发出的请求可能无法撤回。')) return
    const confirm = action === 'retry_confirmed'
    if (confirm && !window.confirm('上次请求结果未知，重新提交可能重复计费。已核对并确定重试？')) return
    await write(path + '/actions', { action, ...(confirm && { confirm_possible_charge: true }) })
  }

  return <article className="job">
    <div className="line between">
      <div className="line">
        <strong>{kinds[current.kind]}</strong>
        <span className="tag" data-state={state}>{states[state]}</span>
        {total != null && total > 0 && <progress max={total} value={done} aria-label="任务进度" />}
        <small>{amount}</small>
      </div>
      <div className="line">
        {current.allowed_actions.map(action => <button key={action} className="quiet" disabled={busy}
          onClick={() => control(action)}>{actions[action]}</button>)}
        <button className="quiet" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
          {expanded ? '收起详情' : '查看详情'}
        </button>
      </div>
    </div>
    {state === 'unknown' && <small>请先核对服务方的处理记录，系统不会自动重试。</small>}
    {state === 'failed' && <small>任务未完成。{current.error_code && '错误代码 ' + current.error_code}</small>}
    {expanded && <div className="job-info">
      <small>已处理 {amount}　任务编号 {job.job_id.slice(0, 8)}</small>
      {state === 'pausing' && <small>当前批次处理完毕后暂停。</small>}
      {state === 'done' && current.kind === 'thumbnail' && <small>可在原记录中查看图片。</small>}
      {state === 'done' && current.kind === 'recognition' && (current.result_source_id
        ? <a href={'#source/' + current.result_source_id} target="_blank" rel="noreferrer">查看识别文字</a>
        : <small>本次识别文字已失效。</small>)}
      {state === 'done' && current.kind === 'cleanup' && <small>已清理失效的图片文件。</small>}
      {detail.error && <small role="alert">{messageFor(detail.error, '任务详情暂时不可用。')}</small>}
    </div>}
    {error && <small role="alert">{error}</small>}
  </article>
}

function List({ token }: { token: string }) {
  const [showShort, setShowShort] = useState(false)
  const [state, setState] = useState('')
  const feed = useFeed<Job>('/jobs' + (state ? '?state=' + state : ''))
  const visible = feed.items.filter(item => showShort || !['thumbnail', 'cleanup'].includes(item.kind)
    || ['failed', 'unknown', 'paused', 'pausing'].includes(item.state))
  const polling = feed.items.some(active)
  const refresh = feed.refetch
  useEffect(() => {
    if (!polling) return
    const timer = window.setInterval(() => {
      if (!document.hidden) void refresh({ cancelRefetch: false })
    }, 2500)
    return () => clearInterval(timer)
  }, [polling, refresh])

  return <>
    <div className="line job-filters">
      <select aria-label="任务状态" value={state} onChange={e => setState(e.target.value)}>
        <option value="">全部状态</option>
        {Object.entries(states).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
      </select>
      <label><input type="checkbox" checked={showShort}
        onChange={e => setShowShort(e.target.checked)} /> 显示短任务</label>
      <button className="quiet" disabled={feed.isFetching} onClick={() => refresh()}>刷新任务</button>
    </div>
    {feed.isSuccess && !visible.length && <small className="job-empty">
      {feed.hasNextPage ? '本页暂无符合条件的任务' : '暂无任务'}
    </small>}
    {visible.map(job => <Row key={job.job_id} job={job} token={token} updated={feed.dataUpdatedAt} />)}
    <More feed={feed} />
  </>
}

export function Jobs({ token }: { token: string }) {
  const [open, setOpen] = useState(false)
  return <section className="panel jobs">
    <div className="panel-heading">
      <h2><button className="device-list" aria-expanded={open} onClick={() => setOpen(!open)}>
        任务中心 <span aria-hidden="true">{open ? '−' : '＋'}</span>
      </button></h2>
      <small>仅显示本人的后台任务</small>
    </div>
    {open && <List token={token} />}
  </section>
}
