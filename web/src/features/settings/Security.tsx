import { useState, type FormEvent } from 'react'
import { api, ApiError, messageFor } from '../../clients/http'
import landscape from '../../lychee.png'
import { RecoveryReceipt } from './Secret'

type Mode = 'recover' | 'password' | 'rotate'
type Props = { token: string; onSessionEnd: () => void }
type Code = { recovery_code: string }
const commands = { recover: '重置密码', password: '确认修改', rotate: '确认换发' }

function CredentialForm({ mode, token, onSessionEnd, onBack }: Props & { mode: Mode; onBack: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [code, setCode] = useState('')
  const anonymous = mode === 'recover'
  const rotate = mode === 'rotate'

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const data = new FormData(event.currentTarget)
    const current_password = data.get('current_password')
    const new_password = data.get('new_password')
    if (!rotate && new_password !== data.get('confirm')) {
      setError('两次新密码输入不一致。')
      return
    }
    setBusy(true)
    setError('')
    try {
      if (mode === 'password') {
        await api<void>('/me/password', { method: 'POST', token, body: { current_password, new_password } })
        onSessionEnd()
      } else {
        const result = await api<Code>(rotate ? '/me/recovery-code' : '/recoveries', {
          method: 'POST', token,
          body: rotate ? { current_password } : {
            login_name: String(data.get('login_name')).trim(),
            recovery_code: String(data.get('recovery_code')).trim(), new_password,
          },
        })
        setCode(result.recovery_code)
      }
    } catch (err) {
      if (err instanceof ApiError && !anonymous && err.code === 'SESSION_EXPIRED') {
        onSessionEnd()
        return
      }
      const fallback = anonymous ? '未能重置密码，请检查登录名和恢复码。' : '操作未完成，请检查当前密码。'
      const uncertain = rotate ? '无法确认结果。请重新验证并换发恢复码。' : '无法确认结果，请尝试用新密码登录。'
      setError(messageFor(err, err instanceof ApiError && err.status < 500 ? fallback : uncertain))
    } finally {
      setBusy(false)
    }
  }

  if (code) return (
    <div className="security-result">
      <p role="status">{rotate ? '恢复码已换发，旧码已失效。' : '密码已重置，请保存新的恢复码。'}</p>
      <RecoveryReceipt code={code} onClose={onBack} action={rotate ? '我已保存' : undefined} />
    </div>
  )

  return (
    <form className="account-form" onSubmit={submit}>
      {anonymous ? <>
        <label>登录名<input name="login_name" autoComplete="username" placeholder="请输入登录名" required /></label>
        <label>恢复码<input name="recovery_code" type="password" autoComplete="off"
          placeholder="请输入离线保存的恢复码" required /></label>
      </> : (
        <label>当前密码<input name="current_password" type="password" autoComplete="current-password"
          placeholder="请验证当前密码" required /></label>
      )}
      {!rotate && <>
        <label>新密码<input name="new_password" type="password" autoComplete="new-password"
          minLength={12} maxLength={1024} placeholder="至少 12 个字符" required /></label>
        <label>确认新密码<input name="confirm" type="password" autoComplete="new-password"
          minLength={12} maxLength={1024} placeholder="请再输入一次" required /></label>
      </>}
      <small>{rotate ? '新码只显示一次，换发后旧恢复码立即失效。' : '新密码不能与旧密码相同。修改后所有设备都需要重新登录。'}</small>
      {error && <small role="alert">{error}</small>}
      <button type="submit" disabled={busy}>{busy ? '正在提交…' : commands[mode]}</button>
      <button type="button" className="quiet" disabled={busy} onClick={onBack}>{anonymous ? '返回登录' : '取消'}</button>
    </form>
  )
}

export function Recover({ token, onSessionEnd }: Props) {
  return (
    <main className="scene entry">
      <img className="landscape" src={landscape} alt="" />
      <div className="intro">
        <h1>找回账号</h1>
        <CredentialForm mode="recover" token={token} onSessionEnd={onSessionEnd} onBack={onSessionEnd} />
      </div>
    </main>
  )
}

export function Security({ token, onSessionEnd }: Props) {
  const [mode, setMode] = useState<'password' | 'rotate'>()
  return (
    <section className="panel security">
      <div className="panel-heading"><h2>账号与安全</h2></div>
      {mode ? (
        <div className="security-form">
          <h3>{mode === 'rotate' ? '换发恢复码' : '修改密码'}</h3>
          <CredentialForm mode={mode} token={token} onSessionEnd={onSessionEnd} onBack={() => setMode(undefined)} />
        </div>
      ) : (
        <div className="security-menu">
          <div className="device">
            <div><strong>登录密码</strong><small>修改后，所有设备都需要重新登录。</small></div>
            <button className="quiet" onClick={() => setMode('password')}>修改密码</button>
          </div>
          <div className="device">
            <div><strong>离线恢复码</strong><small>忘记密码时用于找回书房，换发后旧码失效。</small></div>
            <button className="quiet" onClick={() => setMode('rotate')}>换发恢复码</button>
          </div>
        </div>
      )}
    </section>
  )
}
