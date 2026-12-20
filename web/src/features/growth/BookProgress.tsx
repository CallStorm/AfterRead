import { useState } from 'react'
import { useItem } from '../reading/data'
import { Growth } from './Practice'

type Progress = {
  reading_count: number; reading_days: number; card_count: number
  revision_count: number; practice_count: number; tried_practice_count: number
}

export function BookProgress({ token, bookId }: { token: string; bookId: string }) {
  const [open, setOpen] = useState(false)
  const result = useItem<Progress>('/books/' + bookId + '/progress', open)
  const data = result.data
  return <div className="stack">
    <div className="line">
      <button className="quiet" aria-expanded={open} onClick={() => setOpen(!open)}>本书成长</button>
      {open && result.error && <button className="quiet" onClick={() => result.refetch()}>重新读取</button>}
    </div>
    {open && data && <>
      <div className="today line between">
        <span>阅读 {data.reading_count} 遍</span><span>共 {data.reading_days} 天</span>
        <span>知识卡 {data.card_count} 张</span><span>修订 {data.revision_count} 次</span>
      </div>
      <Growth token={token} bookId={bookId} />
    </>}
  </div>
}
