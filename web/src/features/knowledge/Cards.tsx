import { useState } from 'react'
import { messageFor } from '../../clients/http'
import { More, useFeed, useItem, useWrite } from '../reading/data'
import { DraftEditor } from './DraftEditor'
import { PlanButton } from '../growth/Practice'
import { AnswerHistory, ScheduleForm, useLaunchReview } from './Review'
import { Evidence, Point, type Card, type Draft, type Version } from './Knowledge'

function History({ card }: { card: Card }) {
  const path = '/cards/' + card.card_id + '/versions'
  const versions = useFeed<Version>(path)
  const [selected, select] = useState('')
  const version = useItem<Version>(path + '/' + selected, !!selected)
  return <div className="stack card-history">
    <div className="line">
      {versions.items.map(v => <button key={v.version_id} className="quiet"
        aria-pressed={v.version_id === selected} onClick={() => select(v.version_id)}>第 {v.version_no} 版</button>)}
      <More feed={versions} />
    </div>
    {selected && version.data && <div>
      <small>确认于 {new Date(version.data.confirmed_at).toLocaleDateString('zh-CN')}</small>
      <Point value={version.data} sources />
    </div>}
    {version.error && <small role="alert">该版本已不可用。</small>}
  </div>
}

function CardEntry({ token, card, readingId }: { token: string; card: Card; readingId?: string }) {
  const [panel, setPanel] = useState('')
  const path = '/cards/' + card.card_id
  const launch = useLaunchReview()
  const { write, error, busy } = useWrite(token)
  const version = card.current
  function toggle(name: string) { setPanel(panel === name ? '' : name) }
  async function remove() {
    if (window.confirm('删除这张知识卡和全部历史版本？相关引用将不可用。')) await write(path, undefined, 'DELETE')
  }
  return <article className="paper knowledge-card stack">
    <div className="line between">
      <small>第 {version.version_no} 版　{new Date(version.confirmed_at).toLocaleDateString('zh-CN')}</small>
      {readingId && version.reading_id !== readingId && <small>最新观点来自其他阅读记录</small>}
      {card.archived && <span className="tag">已归档</span>}
    </div>
    <Point value={version} />
    <div className="line">
      {!card.archived && <button disabled={busy} onClick={() => setPanel('revise')}>修订观点</button>}
      {!card.archived && <PlanButton token={token} source={version.source_id} />}
      {!card.archived && <>
        <button className="quiet" disabled={busy} onClick={() => launch(card.card_id, 'self')}>自主温习</button>
        <button className="quiet" aria-expanded={panel === 'schedule'} onClick={() => toggle('schedule')}>温习计划</button>
      </>}
      <button className="quiet" aria-expanded={panel === 'answers'} onClick={() => toggle('answers')}>历次回答</button>
      {!!version.source_ids.length && <button className="quiet" aria-expanded={panel === 'source'}
        onClick={() => toggle('source')}>查看出处</button>}
      <button className="quiet" aria-expanded={panel === 'versions'} onClick={() => toggle('versions')}>历次版本</button>
      <button className="quiet" disabled={busy} onClick={() => write(path + '/archive', {
        archived: !card.archived, base_version_id: version.version_id,
      }, 'PUT')}>{card.archived ? '恢复卡片' : '归档卡片'}</button>
      <button className="quiet danger" disabled={busy} onClick={remove}>删除卡片</button>
    </div>
    {panel === 'source' && <Evidence ids={version.source_ids} />}
    {panel === 'versions' && <History card={card} />}
    {panel === 'schedule' && !card.archived && <ScheduleForm token={token} card={card} />}
    {panel === 'answers' && <AnswerHistory cardId={card.card_id} />}
    {error && <small role="alert">{error}</small>}
    {panel === 'revise' && <DraftEditor token={token} readingId={readingId}
      original={version} close={() => setPanel('')} />}
  </article>
}

function DraftEntry({ draft, token, open }: { draft: Draft; token: string; open: () => void }) {
  const path = '/drafts/' + draft.draft_id
  const { write, error, busy } = useWrite(token)
  const deferred = draft.state === 'deferred'
  async function transition(state: Draft['state']) {
    if (state === 'rejected' && !window.confirm('拒绝后将无法再编辑这份草稿，确定拒绝？')) return
    await write(path + '/state', { expected_revision: draft.revision, state })
  }
  return <article className="paper stack">
    <Point value={draft.content!} />
    <div className="line">
      {deferred ? <button disabled={busy} onClick={() => transition('pending')}>恢复草稿</button> :
        <>
          <button disabled={busy} onClick={open}>查看草稿</button>
          <button className="quiet" disabled={busy} onClick={() => transition('deferred')}>搁置</button>
        </>}
      <button className="quiet danger" disabled={busy} onClick={() => transition('rejected')}>拒绝草稿</button>
    </div>
    {error && <small role="alert">{error}</small>}
  </article>
}

const tabs = { cards: '知识卡片', pending: '待审草稿', deferred: '已搁置', archived: '已归档' }
type Tab = keyof typeof tabs

export function Cards({ token, readingId }: { token: string; readingId?: string }) {
  const [tab, setTab] = useState<Tab>('cards')
  const [creating, create] = useState(false)
  const [selected, select] = useState('')
  const detail = useItem<Draft>('/drafts/' + selected, !!selected)
  const drafts = tab === 'pending' || tab === 'deferred'
  const query = readingId ? '&reading_id=' + readingId : ''
  const cards = useFeed<Card>('/cards?archived=' + (tab === 'archived') + query, !drafts)
  const waiting = useFeed<Draft>('/drafts?state=' + tab + query, drafts)
  const feed = drafts ? waiting : cards
  return <section className="knowledge stack">
    <div className="line between">
      <h3>{readingId ? '本遍整理' : '知识库'}</h3>
      <button onClick={() => create(true)}><span aria-hidden="true">＋</span>新建草稿</button>
    </div>
    <nav className="line" aria-label="知识分类">{(Object.keys(tabs) as Tab[]).map(key =>
      <button key={key} className="quiet" aria-pressed={tab === key} onClick={() => setTab(key)}>{tabs[key]}</button>)}</nav>
    {feed.isSuccess && !feed.items.length && <small className="paper">
      {tab === 'cards' ? '确认后的观点会出现在这里。可以手动起草，也可以从笔记开始。' :
        tab === 'archived' ? '没有归档的知识卡。' : '这里还没有草稿。'}
    </small>}
    {drafts ? waiting.items.map(d => d.content?.kind === 'knowledge' &&
      <DraftEntry key={d.draft_id} draft={d} token={token} open={() => select(d.draft_id)} />) :
      cards.items.map(c => <CardEntry key={c.card_id} card={c} token={token} readingId={readingId} />)}
    <More feed={feed} />
    {creating && <DraftEditor token={token} readingId={readingId} close={() => create(false)} />}
    {selected && detail.data && <DraftEditor key={selected} token={token} draft={detail.data}
      readingId={detail.data.reading_id} close={() => select('')} />}
    {selected && detail.error && <small role="alert">{messageFor(detail.error)}</small>}
  </section>
}
