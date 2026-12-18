import { useId, useState } from 'react'

export function Secret({ label, value }: { label: '恢复码' | '邀请码'; value: string }) {
  const [copied, setCopied] = useState(false)
  const field = useId()
  return (
    <div className="secret">
      <label htmlFor={field}>{label}</label>
      <textarea id={field} value={value} rows={2} readOnly autoComplete="off" spellCheck={false}
        onFocus={event => event.currentTarget.select()} />
      <button type="button" className="quiet" onClick={async event => {
        const input = event.currentTarget.parentElement?.querySelector('textarea')
        try {
          await navigator.clipboard.writeText(value)
          setCopied(true)
        } catch {
          input?.focus()
          input?.select()
        }
      }}>{copied ? '已复制' : '复制'}</button>
    </div>
  )
}

export function RecoveryReceipt({ code, onClose, action = '我已保存，返回登录' }: {
  code: string; onClose: () => void; action?: string
}) {
  return (
    <div className="account-form receipt">
      <Secret label="恢复码" value={code} />
      <small>仅显示这一次。请离线保存，切勿交给他人。密码和恢复码同时丢失时，无法在应用内找回原书房。</small>
      <button type="button" onClick={onClose}>{action}</button>
    </div>
  )
}
