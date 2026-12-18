import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useInfiniteQuery } from '@tanstack/react-query'
import { api, ApiError, messageFor } from '../../clients/http'
import { Secret } from './Secret'
import './settings.css'

const statuses = { active: '正常', invited: '待激活', disabled: '已停用', closed: '已关闭' }
const actions = { revoke: '撤销邀请', disable: '停用', enable: '启用', revoke_sessions: '撤销全部会话' }
type Member = {
  account_id: string
  login_name: string
  status: keyof typeof statuses
  role: 'admin' | 'reader'
  invitation_id?: string
  invitation_expires_at?: string
}
type Page = { items: Member[]; next_cursor?: string }
type Invitation = { invitation_token: string; expires_at: string }
const date = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })

export function Members({ accountId, token, onExpired }: {
  accountId: string; token: string; onExpired: () => void
}) {
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [invite, setInvite] = useState<Invitation>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const keys = useRef(new Map<string, string>())
  const members = useInfiniteQuery({
    queryKey: ['members', accountId],
    initialPageParam: '',
    queryFn: ({ signal, pageParam }) => api<Page>(
      '/admin/members' + (pageParam ? '?cursor=' + encodeURIComponent(pageParam) : ''), { signal },
    ),
    getNextPageParam: page => page.next_cursor || undefined,
  })

  useEffect(() => {
    if (members.error instanceof ApiError && members.error.status === 401) onExpired()
  }, [members.error, onExpired])

  function edit(login = '') {
    setOpen(true)
    setName(login)
    setError('')
    setNote('')
  }

  async function change(request: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setNote('')
    setError('')
    try {
      await request()
      await members.refetch()
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) onExpired()
      else if (err instanceof ApiError && err.status === 409) {
        setError(messageFor(err, '账号或邀请状态已变化，请核对登录名和成员列表。'))
        await members.refetch()
      } else setError(messageFor(err))
    } finally {
      setBusy(false)
    }
  }

  function issue(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void change(async () => {
      const result = await api<Invitation>('/admin/invitations', {
        method: 'POST', token, body: { login_name: name.trim() },
      })
      setInvite(result)
      setOpen(false)
    })
  }

  function perform(member: Member, action: keyof typeof actions) {
    const label = actions[action]
    const who = member.login_name
    const target = action === 'revoke' ? member.invitation_id : member.account_id
    if (!target || (action !== 'enable' && !window.confirm('确认对「' + who + '」执行“' + label + '”吗？'))) return
    const intent = action + ':' + target
    void change(async () => {
      const key = keys.current.get(intent) ?? crypto.randomUUID()
      keys.current.set(intent, key)
      const id = encodeURIComponent(target)
      if (action === 'revoke') {
        await api('/admin/invitations/' + id, { method: 'DELETE', token, key })
      } else {
        await api('/admin/members/' + id + '/actions', { method: 'POST', token, key, body: { action } })
      }
      keys.current.delete(intent)
      setNote(who + ' · ' + label + '操作已完成')
      if (action === 'revoke') setInvite(undefined)
    })
  }

  return (
    <section className="panel">
      <div className="panel-heading">
        <h2>成员管理</h2>
        {!open && !invite && <button className="quiet" onClick={() => edit()}>邀请成员</button>}
      </div>
      {open && (
        <form className="account-form member-form" onSubmit={issue}>
          <label>成员登录名<input name="login_name" value={name} autoComplete="off" required maxLength={80}
            onChange={e => setName(e.target.value)} disabled={busy} placeholder="为新读者预留一个登录名" /></label>
          <div className="row-actions">
            <button type="submit" disabled={busy || !name.trim()}>生成邀请</button>
            <button type="button" className="quiet" disabled={busy} onClick={() => { setOpen(false); setError('') }}>取消</button>
          </div>
        </form>
      )}
      {invite && (
        <div className="account-form receipt member-receipt">
          <strong>邀请已生成 · {name.trim()}</strong>
          <Secret label="邀请码" value={invite.invitation_token} />
          <small>有效至 {date.format(new Date(invite.expires_at))}。邀请码只显示这一次，请把登录名和邀请码私下交给本人。</small>
          <button type="button" onClick={() => setInvite(undefined)}>已保存</button>
        </div>
      )}
      {note && <small role="status">{note}</small>}
      {error && <small role="alert">{error}</small>}
      {members.isPending && <small>正在读取成员…</small>}
      {members.isError && <button className="quiet" onClick={() => members.refetch()}>重新读取成员</button>}
      {members.data?.pages.flatMap(page => page.items).map(member => {
        const me = member.account_id === accountId
        const until = member.invitation_expires_at && new Date(member.invitation_expires_at)
        const pending = member.invitation_id && until && until.getTime() > Date.now()
        const available = !open && !invite && !busy
        return (
          <div className="device member" key={member.account_id}>
            <div>
              <strong>{member.login_name}</strong>
              <small>{member.role === 'admin' ? '管理员' : '读者'} · {statuses[member.status]}
                {pending && until && ' · 邀请有效至 ' + date.format(until)}</small>
            </div>
            {me ? <span className="tag">本人</span> : (
              <div className="row-actions">
                {member.status === 'invited' && (pending
                  ? <button disabled={!available} className="quiet" onClick={() => perform(member, 'revoke')}>撤销邀请</button>
                  : <button disabled={!available} className="quiet" onClick={() => edit(member.login_name)}>重新邀请</button>)}
                {member.status === 'active' && <>
                  <button disabled={!available} className="quiet" onClick={() => perform(member, 'revoke_sessions')}>撤销全部会话</button>
                  <button disabled={!available} className="quiet warning" onClick={() => perform(member, 'disable')}>停用</button>
                </>}
                {member.status === 'disabled' && <button disabled={!available} className="quiet" onClick={() => perform(member, 'enable')}>启用</button>}
              </div>
            )}
          </div>
        )
      })}
      {members.hasNextPage && (
        <button className="quiet" disabled={members.isFetching} onClick={() => members.fetchNextPage()}>查看更多成员</button>
      )}
    </section>
  )
}
