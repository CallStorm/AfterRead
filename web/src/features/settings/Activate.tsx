import { useState, type FormEvent } from 'react'
import { api, ApiError, messageFor } from '../../clients/http'
import landscape from '../../lychee.png'
import { RecoveryReceipt } from './Secret'

export function NewPassword() {
  return (
    <>
      <label>密码<input name="password" type="password" placeholder="至少 12 个字符"
        autoComplete="new-password" required minLength={12} maxLength={1024} /></label>
      <label>确认密码<input name="confirm" type="password" placeholder="请再输入一次"
        autoComplete="new-password" required minLength={12} maxLength={1024} /></label>
    </>
  )
}

export function Activate({ token, onBack }: { token: string; onBack: () => void }) {
  const [code, setCode] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const form = new FormData(event.currentTarget)
    if (form.get('password') !== form.get('confirm')) {
      setError('两次密码输入不一致。')
      return
    }
    setError('')
    setBusy(true)
    try {
      const receipt = await api<{ recovery_code: string }>('/activations', {
        method: 'POST', token, body: {
          invitation_token: String(form.get('invitation_token')).trim(),
          display_name: String(form.get('display_name')).trim(),
          timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Shanghai',
          password: form.get('password'),
        },
      })
      setCode(receipt.recovery_code)
    } catch (err) {
      setError(messageFor(err, err instanceof ApiError && err.status < 500
        ? '激活未完成。请检查邀请码、显示名和密码，或联系管理员重新邀请。'
        : '未能确认激活结果，请先尝试用新密码登录。'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="scene entry">
      <img className="landscape" src={landscape} alt="" />
      <div className="intro">
        <h1>{code ? '账号已激活' : '激活账号'}</h1>
        {code ? <RecoveryReceipt code={code} onClose={onBack} /> : (
          <form className="account-form" onSubmit={submit}>
            <label>邀请码<input name="invitation_token" autoComplete="off" spellCheck={false}
              placeholder="填写管理员发给你的邀请码" required /></label>
            <label>显示名<input name="display_name" autoComplete="nickname" maxLength={80}
              placeholder="希望如何称呼你" required /></label>
            <NewPassword />
            {error && <small role="alert">{error}</small>}
            <button type="submit" disabled={busy}>{busy ? '正在激活…' : '激活账号'}</button>
            <button type="button" className="quiet" onClick={onBack} disabled={busy}>返回登录</button>
          </form>
        )}
      </div>
    </main>
  )
}
