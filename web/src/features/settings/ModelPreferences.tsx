import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, ApiError, messageFor } from '../../clients/http'
import { useWrite } from '../reading/data'
import './models.css'

const purposes = { chat: '文字伴读', vision: '图片识别', embedding: '向量检索', rerank: '结果重排' }
type Purpose = keyof typeof purposes
export type Binding = {
  binding_id: string; purpose: Purpose; alias: string; recipient: string; revision: number
  enabled: boolean; system_default: boolean; personal_override: boolean; dimensions?: number
}
type Props = { token: string; admin: boolean }

// Resolve defaults and overrides only from a complete directory.
export async function directory({ signal }: { signal: AbortSignal }) {
  const items: Binding[] = []
  let cursor: string | undefined
  do {
    const path = '/models' + (cursor ? '?cursor=' + encodeURIComponent(cursor) : '')
    const page: { items: Binding[]; next_cursor?: string } = await api(path, { signal })
    items.push(...page.items)
    cursor = page.next_cursor
  } while (cursor)
  return items
}

function modelError(error: unknown) {
  const detail = error instanceof ApiError && error.status === 409
    ? '用途、接收方、版本或状态不匹配，请刷新目录并核对网关。'
    : error instanceof ApiError && error.status === 422 ? '请核对别名、接收方和维度。'
    : '暂时无法保存，请检查网关目录及访问权限。'
  return messageFor(error, detail)
}

function Directory({ token, admin }: Props) {
  const feed = useQuery({ queryKey: ['study', '/models'], queryFn: directory, retry: false })
  const [purpose, choose] = useState<Purpose>('chat')
  const [notice, notify] = useState('')
  const { busy, error, write, clearError } = useWrite(token, modelError)
  const records = feed.data?.filter(item => item.purpose === purpose) ?? []
  const personal = records.find(item => item.personal_override)
  const standard = records.find(item => item.system_default)
  const embedding = purpose === 'embedding'
  const pending = busy || feed.isFetching
  async function save(path: string, body: object, success: string, create = false) {
    notify('')
    if (await write(path, body, create ? 'POST' : 'PUT')) {
      notify(success)
      return true
    }
  }
  function prefer(binding_id?: string) {
    return save('/me/model-preferences', { purpose, binding_id },
      binding_id ? '已保存个人偏好。' : '已恢复系统默认。')
  }
  return <div className="stack model-list">
    <div className="line between">
      <div className="line">{Object.entries(purposes).map(([key, label]) =>
        <button key={key} className="quiet" disabled={busy} aria-pressed={key === purpose}
          onClick={() => { choose(key as Purpose); notify(''); clearError() }}>{label}</button>)}</div>
      <button className="quiet" disabled={pending} onClick={() => { notify(''); clearError(); void feed.refetch() }}>刷新目录</button>
    </div>
    {feed.isPending ? <small>正在读取目录…</small> : feed.isError ?
      <small role="alert">目录读取失败，请刷新重试。</small> : <>
      <div className="line between">
        <small>{personal ? personal.enabled ? '使用个人偏好' : '我的偏好已停用，请重新选择或恢复系统默认。'
          : !standard ? '尚未设置系统默认' : standard.enabled ? '跟随系统默认' : '系统默认已停用'}</small>
        {personal && !embedding && <button disabled={pending} className="quiet"
          onClick={() => prefer()}>恢复系统默认</button>}
      </div>
      {embedding && <small>更换向量模型需要先重建索引，当前版本暂不支持切换。</small>}
      {!records.length && <small>尚未登记模型</small>}
      {records.map(item => {
        const id = item.binding_id
        return <article className="line between" key={id}>
          <div>
            <div className="line">
              <strong>{item.alias}</strong>
              {item.system_default && <span className="tag">系统默认</span>}
              {item.personal_override && <span className="tag">我的偏好</span>}
              {!item.enabled && <span className="tag">已停用</span>}
            </div>
            <small>接收方 {item.recipient} · 第 {item.revision} 版{item.dimensions && ' · ' + item.dimensions + ' 维'}</small>
          </div>
          <div className="line">
            {item.enabled && !item.personal_override && !embedding &&
              <button disabled={pending} onClick={() => prefer(id)}>选为我的偏好</button>}
            {admin && item.enabled && !item.system_default && !(standard && embedding) &&
              <button className="quiet" disabled={pending} onClick={() =>
                save('/admin/model-defaults', { purpose, binding_id: id }, '已更新系统默认。')}>设为系统默认</button>}
            {admin && <button className="quiet" disabled={pending} onClick={() =>
              save('/admin/model-bindings/' + id + '/status', { enabled: !item.enabled },
                item.enabled ? '已停用，受影响的读者需要重新选择。' : '已核验并启用。')}>
              {item.enabled ? '停用' : '启用'}</button>}
          </div>
        </article>
      })}
      {admin && <form key={purpose} onSubmit={async e => {
        e.preventDefault()
        const form = e.currentTarget
        const values = new FormData(form)
        const body = { purpose, alias: String(values.get('alias')).trim(),
          recipient: String(values.get('recipient')).trim(),
          dimensions: embedding ? Number(values.get('dimensions')) : undefined }
        if (await save('/admin/model-bindings', body, '已登记，请核对后启用。', true)) form.reset()
      }}>
        <strong>登记{purposes[purpose]}用途</strong>
        <small>填写网关已有的模型标识和接收方。Bifrost 请使用完整模型名。供应商和密钥在网关管理。</small>
        <fieldset className="line" disabled={pending}>
          <label>网关别名<input required name="alias" autoComplete="off" /></label>
          <label>接收方<input required name="recipient" autoComplete="off" /></label>
          {embedding && <label>向量维度<input required type="number" name="dimensions" min="1" /></label>}
          <button>核验并登记</button>
        </fieldset>
      </form>}
    </>}
    {error && <small role="alert">{error}</small>}
    {notice && <small role="status">{notice}</small>}
  </div>
}

export function ModelPreferences(props: Props) {
  const [open, setOpen] = useState(false)
  return <section className="panel" id="models">
    <div className="panel-heading">
      <h2><button className="device-list" aria-expanded={open} onClick={() => setOpen(!open)}>
        模型偏好 <span aria-hidden="true">{open ? '−' : '＋'}</span>
      </button></h2>
      <small>按用途选择接收方</small>
    </div>
    {open && <Directory {...props} />}
  </section>
}
