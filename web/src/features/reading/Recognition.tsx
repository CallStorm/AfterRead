import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, ApiError, messageFor } from '../../clients/http'
import { directory } from '../settings/ModelPreferences'
import { Permissions } from '../companion/SourcePicker'
import { More, useFeed, useItem, useWrite } from './data'
import { imageUrl, Preview } from './Uploads'

type Version = {
  source_id: string; ocr_version_id: string; version_no: number; text: string; origin: 'model' | 'correction'
}
type Job = { job_id: string; state: 'queued' | 'running' | 'done' | 'cancelled' | 'failed' | 'unknown' }

function explain(error: unknown) {
  const detail = error instanceof ApiError && error.code === 'REVISION_CONFLICT'
    ? '已有更新版本。你的校正内容已保留，请先对照最新版。'
    : '请核对图片、模型偏好或任务中心的识别状态。'
  return messageFor(error, detail)
}

function ImageText({ id, index, token }: { id: string; index: number; token: string }) {
  const path = '/assets/' + id
  const asset = useItem<{ source_id: string }>(path)
  const versions = useFeed<Version>(path + '/recognitions')
  const latest = versions.items[0]
  const models = useQuery({ queryKey: ['study', '/models'], queryFn: directory, retry: false })
  const vision = models.data?.filter(item => item.purpose === 'vision') ?? []
  const model = vision.find(item => item.personal_override) ?? vision.find(item => item.system_default)
  const [consent, agree] = useState('')
  const [permissions, show] = useState(false)
  const [jobId, track] = useState('')
  const [base, edit] = useState('')
  const [text, change] = useState('')
  const { busy, write, error, clearError } = useWrite(token, explain)
  const job = useQuery({
    queryKey: ['study', '/jobs/' + jobId], enabled: !!jobId,
    queryFn: ({ signal }) => api<Job>('/jobs/' + jobId, { signal }), retry: false,
    refetchInterval: q => ['queued', 'running'].includes(q.state.data?.state ?? '') ? 1200 : false,
  })
  const state = job.data?.state
  const waiting = jobId && (!state || state === 'queued' || state === 'running')
  const { refetch } = versions
  useEffect(() => {
    if (state === 'done') void refetch()
  }, [state, refetch])
  async function start() {
    if (!asset.data || !model?.enabled || consent !== model.binding_id) return
    const result = await write<Job>(path + '/recognitions', {
      source_id: asset.data.source_id, binding_id: consent, consent: 'once',
    })
    agree('')
    if (result) track(result.value.job_id)
  }
  async function correct() {
    const result = await write<Version>(path + '/corrections', { base_version_id: base, text: text.trim() })
    if (result) edit('')
    else await refetch()
  }
  return <div className="stack">
    <div className="line">
      <a href={imageUrl(id)} target="_blank" rel="noreferrer">
        <Preview id={id} alt={'查看第 ' + index + ' 张原图'} className="recognition-preview" />
      </a>
      <div className="stack">
        {models.isSuccess && model?.enabled ? <>
          <strong>{model.alias} · {model.recipient} · 第 {model.revision} 版</strong>
          <label><input type="checkbox" disabled={busy || !!waiting || !!base}
            checked={consent === model.binding_id} onChange={e => agree(e.target.checked ? model.binding_id : '')} />
            仅本次发送第 {index} 张原图</label>
          <div className="line">
            <button disabled={!asset.data || consent !== model.binding_id || busy || !!waiting || !!base}
              onClick={start}>开始识别</button>
            <small>只发送这张图，识别文字不会自动加入讨论。</small>
          </div>
        </> : <small>请先在「模型偏好」确认图片识别的接收方。</small>}
      </div>
    </div>
    {job.isError && <button className="quiet" onClick={() => job.refetch()}>重新查询任务</button>}
    {waiting && <small role="status">正在处理，请稍候。可在任务中心取消。</small>}
    {state === 'unknown' && <small role="alert">结果待核实，可能已计费。请先核实再重新授权，系统不会自动重试。</small>}
    {state === 'failed' && <small role="alert">未能识别，请核对网关和接收方。</small>}
    {state === 'cancelled' && <small>任务已取消。</small>}
    <div className="line between">
      <strong>文字版本</strong>
      <button className="quiet" disabled={busy} onClick={() => refetch()}>刷新版本</button>
      {latest && !base && <button className="quiet" disabled={!!waiting} onClick={() => {
        clearError(); agree(''); edit(latest.ocr_version_id); change(latest.text)
      }}>校正文字</button>}
    </div>
    {base && <div className="stack">
      <label>校正内容<textarea rows={6} value={text} disabled={busy} onChange={e => change(e.target.value)} /></label>
      <div className="line">
        {latest && base !== latest.ocr_version_id &&
          <button className="quiet" onClick={() => { edit(latest.ocr_version_id); clearError() }}>
            以第 {latest.version_no} 版为基础</button>}
        <button disabled={busy || !text.trim() || base !== latest?.ocr_version_id} onClick={correct}>保存校正</button>
        <button className="quiet" disabled={busy} onClick={() => { edit(''); clearError() }}>取消校正</button>
      </div>
    </div>}
    {error && <small role="alert">{error}</small>}
    {versions.isSuccess && !latest && <small>还没有识别文字。</small>}
    {versions.items.map(v => <section key={v.source_id}>
      <small>第 {v.version_no} 版 · {v.origin === 'model' ? '模型识别' : '人工校正'}</small>
      <div className="recognition-text">{v.text}</div>
    </section>)}
    <More feed={versions} />
    {asset.data && <>
      <button className="quiet" aria-expanded={permissions} disabled={!!base}
        onClick={() => show(!permissions)}>本图授权</button>
      {permissions && !base && <Permissions token={token} models={models.data ?? []} sourceId={asset.data.source_id} />}
    </>}
  </div>
}

export function Recognition({ token, ids }: { token: string; ids: string[] }) {
  const [id, select] = useState('')
  return <section className="recognition stack">
    <label>选择原图<select value={id} onChange={e => select(e.target.value)}>
      <option value="">请选择一张书摘图片</option>
      {ids.map((key, i) => <option key={key} value={key}>第 {i + 1} 张</option>)}
    </select></label>
    {id && <ImageText key={id} id={id} index={ids.indexOf(id) + 1} token={token} />}
  </section>
}
