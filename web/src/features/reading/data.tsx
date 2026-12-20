import { useRef, useState } from 'react'
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError, messageFor } from '../../clients/http'

type Page<T> = { items: T[]; next_cursor?: string }

export function useItem<T>(path: string, enabled = true) {
  return useQuery({
    queryKey: ['study', path], enabled,
    queryFn: ({ signal }) => api<T>(path, { signal }),
    retry: false,
  })
}

export function useFeed<T, Meta = unknown>(path: string, enabled = true) {
  const result = useInfiniteQuery({
    queryKey: ['study', path], enabled, initialPageParam: '',
    queryFn: ({ signal, pageParam }) => {
      const suffix = (path.includes('?') ? '&' : '?') + 'cursor=' + encodeURIComponent(pageParam)
      return api<Page<T> & Meta>(pageParam ? path + suffix : path, { signal })
    },
    getNextPageParam: page => page.next_cursor,
    retry: false,
  })
  return { ...result, items: result.data?.pages.flatMap(page => page.items) ?? [] }
}

export function More({ feed }: { feed: ReturnType<typeof useFeed<unknown>> }) {
  if (feed.isPending) return <small>读取中…</small>
  if (feed.error) return <div role="alert">{messageFor(feed.error, '未能读取。')}
    <button className="quiet" type="button" onClick={() => feed.isFetchNextPageError
      ? feed.fetchNextPage() : feed.refetch()}>重新加载</button>
  </div>
  if (!feed.hasNextPage) return null
  return <button type="button" className="quiet" disabled={feed.isFetching}
    onClick={() => feed.fetchNextPage()}>加载更多</button>
}

export function useWrite(token: string, formatError?: (error: unknown) => string) {
  const cache = useQueryClient()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const pending = useRef(false)
  const intent = useRef<{ text: string; key: string } | null>(null)

  async function write<T>(path: string, body?: unknown, method: 'POST' | 'PUT' | 'DELETE' = 'POST') {
    if (pending.current) return
    pending.current = true
    setBusy(true)
    setError('')
    const text = JSON.stringify([method, path, body])
    if (intent.current?.text !== text) intent.current = { text, key: crypto.randomUUID() }
    try {
      const value = await api<T>(path, { token, method, body, key: intent.current.key })
      intent.current = null
      await cache.invalidateQueries({ queryKey: ['study'] })
      return { value }
    } catch (e) {
      const detail = e instanceof ApiError && e.status === 409 ? '内容有变化或与已有记录冲突，请刷新核对。'
        : e instanceof ApiError && e.status === 422 ? '请检查填写的内容和图片。'
        : '保存失败，请稍后重试。'
      setError(formatError ? formatError(e) : messageFor(e, detail))
    } finally {
      setBusy(false)
      pending.current = false
    }
  }
  return { busy, error, write, clearError: () => setError('') }
}
