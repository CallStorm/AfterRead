import { More, useFeed, useWrite } from '../reading/data'

type Suggestion = { recommendation_id: string; title: string; reason: string; rank: number; decision?: string }

export function Recommendations({ token }: { token: string }) {
  const feed = useFeed<Suggestion>('/recommendations')
  const { busy, write, error } = useWrite(token)
  const books = feed.items.filter(item => item.decision !== 'ignored')
  return <div className="stack recommendations">
    {feed.isSuccess && !books.length && <small>在讨论中选择「荐书」，发送问题后可在这里查看候选。</small>}
    {books.map(({ recommendation_id, title, reason, rank, decision }) => <article key={recommendation_id}>
      <strong>{rank} · {title}</strong><p>{reason}</p>
      {decision ? <small>已加入书架</small> : <div className="line">
        <button disabled={busy} onClick={() => write('/books', { title, recommendation_id })}>加入想读</button>
        <button disabled={busy} className="quiet" onClick={() => write('/recommendations/' + recommendation_id + '/ignore')}>忽略推荐</button>
      </div>}
    </article>)}
    {error && <small role="alert">{error}</small>}
    <More feed={feed} />
  </div>
}
