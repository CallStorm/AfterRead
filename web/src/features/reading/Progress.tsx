import { useState } from 'react'
import { More, useFeed, useWrite } from './data'

type Footprint = {
  session_id: string; occurred_at: string; minutes?: number; location?: string; progress_pct?: number
}

function pad(n: number) { return String(n).padStart(2, '0') }

function localTime() {
  const date = new Date()
  return [date.getFullYear(), pad(date.getMonth() + 1), pad(date.getDate())].join('-')
    + 'T' + [pad(date.getHours()), pad(date.getMinutes())].join(':')
}

// Use the offset on the chosen day, including DST for backdated entries.
function withOffset(value: string) {
  const minutes = -new Date(value).getTimezoneOffset()
  const hours = Math.floor(Math.abs(minutes) / 60)
  return value + ':00' + (minutes >= 0 ? '+' : '-') + pad(hours) + ':' + pad(Math.abs(minutes) % 60)
}

export function Progress({ token, readingId, active }: { token: string; readingId: string; active: boolean }) {
  const path = '/readings/' + readingId + '/sessions'
  const feed = useFeed<Footprint>(path)
  const { busy, error, write } = useWrite(token)
  const [when, setWhen] = useState(localTime)
  const [location, setLocation] = useState('')
  const [pct, setPct] = useState('')
  const [minutes, setMinutes] = useState('')
  const latest = feed.items.find(item => item.progress_pct != null)?.progress_pct
  async function submit() {
    const result = await write(path, {
      occurred_at: withOffset(when), location: location.trim() || undefined,
      minutes: minutes ? +minutes : undefined, progress_pct: pct ? +pct : undefined,
    })
    if (result) {
      setLocation('')
      setPct('')
      setMinutes('')
      setWhen(localTime())
    }
  }

  return <section className="paper progress">
    <div className="line between"><h3>阅读足迹</h3>
      {latest != null && <span className="tag">{latest}%</span>}</div>
    {latest != null && <progress max="100" value={latest} aria-label="本遍进度" />}
    {active && <form onSubmit={e => { e.preventDefault(); void submit() }}>
      <fieldset disabled={busy} className="stack">
        <label>读到哪里<input value={location} onChange={e => setLocation(e.target.value)} placeholder="页码、章节或位置" /></label>
        <div className="pair">
          <label>进度百分比<input type="number" min="0" max="100" step="any" value={pct}
            onChange={e => setPct(e.target.value)} placeholder="0 – 100" /></label>
          <label>阅读分钟数<input type="number" min="0" value={minutes}
            onChange={e => setMinutes(e.target.value)} placeholder="选填" /></label>
        </div>
        <label>阅读时间<input type="datetime-local" required value={when} onChange={e => setWhen(e.target.value)} /></label>
        <button disabled={!location.trim() && !pct && !minutes}>保存进度</button>
      </fieldset>
      {error && <small role="alert">{error}</small>}
    </form>}
    {feed.items.map(item => <div key={item.session_id} className="footprint">
      <small>{item.occurred_at.slice(0, 16).replace('T', '　')}</small>
      {[item.location, item.progress_pct != null && item.progress_pct + '%',
        item.minutes != null && item.minutes + ' 分钟'].filter(Boolean).join(' · ')}
    </div>)}
    <More feed={feed} />
  </section>
}
