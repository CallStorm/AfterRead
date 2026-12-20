import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError, messageFor } from '../clients/http'
import landscape from '../lychee.png'
import { Activate } from '../features/settings/Activate'
import { Members } from '../features/settings/Members'
import { Shelf } from '../features/library/Shelf'
import { Jobs } from '../features/settings/Jobs'
import { ModelPreferences } from '../features/settings/ModelPreferences'
import { ReviewGate } from '../features/knowledge/Review'
import { Recover, Security } from '../features/settings/Security'

export type Account = {
  account_id: string
  display_name: string
  role: 'admin' | 'reader'
  timezone: string
}
type Snapshot = { csrf_token: string; account?: Account }
type Device = { session_id: string; current: boolean; last_seen_at: string; label: string }
type DevicePage = { items: Device[]; next_cursor?: string }

export function Session() {
  const cache = useQueryClient()
  const [state, setState] = useState<Snapshot>()
  const [error, setError] = useState('')
  const channel = useRef<BroadcastChannel | null>(null)
  const request = useRef<AbortController | null>(null)
  const identity = useRef<string | undefined>(undefined)
  const pendingBroadcast = useRef(false)

  const install = useCallback((next?: Snapshot) => {
    request.current?.abort()
    if (identity.current !== next?.csrf_token) {
      cache.clear()
      identity.current = next?.csrf_token
    }
    setError('')
    setState(next)
  }, [cache])

  const sync = useCallback(async (notify = false) => {
    // A foreground refresh may replace the request that started the transition.
    pendingBroadcast.current ||= notify
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    try {
      // A cookie-less GET can set a new anonymous cookie for the entire origin.
      const read = () => api<Snapshot>('/session', { signal: controller.signal })
      const next = await navigator.locks.request('afterread-session', { signal: controller.signal }, read)
      if (controller.signal.aborted) return
      install(next)
    } catch (err) {
      if (controller.signal.aborted) return
      install()
      setError(messageFor(err, '无法读取登录状态，请重试。'))
    }
    if (pendingBroadcast.current) {
      pendingBroadcast.current = false
      channel.current?.postMessage('changed')
    }
  }, [install])

  useEffect(() => {
    const changes = new BroadcastChannel('afterread-session')
    channel.current = changes
    const reload = () => { install(); void sync() }
    changes.onmessage = reload
    const visible = () => { if (!document.hidden) void sync() }
    const restored = (event: PageTransitionEvent) => { if (event.persisted) reload() }
    document.addEventListener('visibilitychange', visible)
    window.addEventListener('pageshow', restored)
    void sync()
    return () => {
      request.current?.abort()
      changes.close()
      cache.clear()
      document.removeEventListener('visibilitychange', visible)
      window.removeEventListener('pageshow', restored)
    }
  }, [cache, install, sync])

  if (!state) return (
    <main className="scene">
      <img className="landscape" src={landscape} alt="" />
      <div className="intro" role="status">
        <h1>{error || '正在打开书房'}</h1>
        {error && <button type="button" onClick={() => void sync()}>重新连接</button>}
      </div>
    </main>
  )

  // Ignore completions from an unmounted page. Re-read the current Cookie after
  // login or logout and broadcast only once the replacement session is ready.
  const changed = () => {
    if (identity.current !== state.csrf_token) return
    install()
    void sync(true)
  }

  if (!state.account) return (
    <SignIn key={state.csrf_token} token={state.csrf_token} onLogin={changed} />
  )

  return <ReviewGate key={state.csrf_token} token={state.csrf_token}>
    <Study token={state.csrf_token} account={state.account} onExpired={changed} />
  </ReviewGate>
}

function SignIn({ token, onLogin }: { token: string; onLogin: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [visible, setVisible] = useState(false)
  const [screen, setScreen] = useState<'activate' | 'recover'>()
  const pending = useRef<AbortController | null>(null)

  useEffect(() => () => pending.current?.abort(), [])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending.current) return
    const controller = new AbortController()
    pending.current = controller
    const form = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    try {
      await api<Snapshot>('/session', {
        signal: controller.signal,
        method: 'POST', token, body: { login_name: String(form.get('login_name')).trim(), password: form.get('password') },
      })
      if (!controller.signal.aborted) onLogin()
    } catch (err) {
      if (controller.signal.aborted) return
      setError(messageFor(err, err instanceof ApiError && err.status === 401
        ? '登录名或密码不正确，请再试一次。' : '登录未完成，请稍后重试。'))
    } finally {
      pending.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  // Anonymous navigation must leave an unsaved recovery code in another tab intact.
  const backToLogin = () => setScreen(undefined)
  if (screen === 'activate') return <Activate token={token} onBack={backToLogin} />
  if (screen === 'recover') return <Recover token={token} onSessionEnd={backToLogin} />
  return (
    <main className="scene entry">
      <img className="landscape" src={landscape} alt="" />
      <div className="intro">
        <h1>登录书房</h1>
        <p>掩卷沉思，读有所获。</p>
        <form className="account-form" onSubmit={submit}>
          <label>登录名<input name="login_name" autoComplete="username" placeholder="请输入登录名" required /></label>
          <div>
            <label htmlFor="pass">密码</label>
            <div className="password-field">
              <input type={visible ? 'text' : 'password'} id="pass" name="password"
                autoComplete="current-password" placeholder="请输入密码" required />
              <button type="button" className="quiet" aria-label={visible ? '隐藏密码' : '显示密码'}
                onClick={() => setVisible(!visible)}>
                <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                  strokeWidth="1.55" aria-hidden="true">
                  <path d="M2 12Q12 -3 22 12Q12 27 2 12Z" /><circle cx="12" cy="12" r="3" />
                  {visible && <path d="M3 3L21 21" />}
                </svg>
              </button>
            </div>
          </div>
          {error && <small role="alert">{error}</small>}
          <button type="submit" disabled={busy}>{busy ? '正在登录…' : '登录'}</button>
        </form>
        <div className="sign-links">
          <button type="button" className="quiet" disabled={busy} onClick={() => setScreen('activate')}>有邀请码，激活账号</button>
          <button type="button" className="quiet" disabled={busy} onClick={() => setScreen('recover')}>忘记密码</button>
        </div>
      </div>
    </main>
  )
}

const seen = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })

function Study({ account, token, onExpired }: { account: Account; token: string; onExpired: () => void }) {
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const pendingKeys = useRef(new Map<string, string>())
  const devices = useInfiniteQuery({
    queryKey: ['devices', account.account_id],
    initialPageParam: '',
    queryFn: ({ pageParam, signal }) => api<DevicePage>(
      '/me/sessions' + (pageParam ? '?cursor=' + encodeURIComponent(pageParam) : ''), { signal },
    ),
    getNextPageParam: page => page.next_cursor || undefined,
  })

  useEffect(() => {
    if (devices.error instanceof ApiError && devices.error.status === 401) onExpired()
  }, [devices.error, onExpired])

  async function revoke(id?: string) {
    if (busy) return
    setBusy(true)
    setMessage('')
    try {
      if (id && !pendingKeys.current.has(id)) pendingKeys.current.set(id, crypto.randomUUID())
      await api(id ? '/me/sessions/' + encodeURIComponent(id) : '/session', {
        method: 'DELETE', token, key: id ? pendingKeys.current.get(id) : undefined,
      })
      if (!id) onExpired()
      else {
        pendingKeys.current.delete(id)
        await devices.refetch()
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) onExpired()
      else setMessage(messageFor(err, '未能撤销登录，请检查连接后重试。'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="study">
      <section className="scene banner">
        <img className="landscape" src={landscape} alt="" />
        <div className="intro">
          <h1>我的书房</h1>
          <p>{account.display_name}，欢迎回来。</p>
        </div>
      </section>
      <Shelf token={token} />
      <Jobs token={token} />
      <ModelPreferences token={token} admin={account.role === 'admin'} />
      <section className="panel" id="devices">
        <div className="panel-heading">
          <h2>
            <button type="button" className="device-list" title="刷新登录设备" onClick={() => devices.refetch()}>
              登录设备
              <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none"
                stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                <path d="M20 10a8.3 8.3 0 1 0-.9 6M20 4v6h-6" />
              </svg>
            </button>
          </h2>
          <button className="quiet" disabled={busy} onClick={() => revoke()}>退出登录</button>
        </div>
        {devices.isPending && <small>正在读取设备…</small>}
        {devices.isError && <button className="quiet" onClick={() => devices.refetch()}>重新读取设备</button>}
        {message && <small role="alert">{message}</small>}
        {devices.data?.pages.flatMap(page => page.items).map(device => (
          <div className="device" key={device.session_id}>
            <div><strong>{device.label}</strong><small>最近使用　{seen.format(new Date(device.last_seen_at))}</small></div>
            {device.current ? <span className="tag">当前设备</span> :
              <button disabled={busy} className="quiet" onClick={() => revoke(device.session_id)}>撤销</button>}
          </div>
        ))}
        {devices.hasNextPage && (
          <button className="quiet" disabled={devices.isFetching} onClick={() => devices.fetchNextPage()}>
            查看更多设备
          </button>
        )}
      </section>
      {account.role === 'admin' && <Members accountId={account.account_id} token={token} onExpired={onExpired} />}
      <Security token={token} onSessionEnd={onExpired} />
    </main>
  )
}
