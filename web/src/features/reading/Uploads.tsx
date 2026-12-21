import { useEffect, useRef, useState } from 'react'
import { api, ApiError, messageFor } from '../../clients/http'
import './uploads.css'

type Asset = { asset_id: string; state: 'pending' | 'ready' | 'failed' | 'deleted' }
type Row = {
  key: string; id?: string; file?: File; putKey?: string
  state: 'saving' | 'ready' | 'failed' | 'cleanup'
  error?: string
}

export function imageUrl(id: string, variant = 'original') {
  return '/api/v1/assets/' + encodeURIComponent(id) + '/content?variant=' + variant
}

// A committed note can be read before its worker has generated the preview.
export function Preview({ id, alt, className, onError }: {
  id: string; alt: string; className?: string; onError?: () => void
}) {
  const [missing, setMissing] = useState<string>()
  const original = missing === id
  return <img loading="lazy" className={className} alt={alt}
    src={imageUrl(id, original ? 'original' : 'thumbnail')}
    onError={() => original ? onError?.() : setMissing(id)} />
}

export function useUploads(token: string, kind: 'cover' | 'page', initial: string[] = []) {
  const [rows, setRows] = useState<Row[]>(() => initial.map(id => ({ id, key: id, state: 'ready' })))
  const controllers = useRef(new Map<string, AbortController>())
  useEffect(() => {
    const active = controllers.current
    return () => active.forEach(c => c.abort())
  }, [])

  async function upload(row: Row, previous?: Promise<void>) {
    const file = row.file
    if (!file || controllers.current.has(row.key)) return
    const controller = new AbortController()
    const { signal } = controller
    controllers.current.set(row.key, controller)
    const patch = (changes: Partial<Row>) => {
      if (!signal.aborted) setRows(items => items.map(item => item.key === row.key ? { ...item, ...changes } : item))
    }
    patch({ state: 'saving', error: undefined })
    let id = row.id
    try {
      // Register queued files before waiting so unmount cancels the entire batch.
      if (previous) await previous
      if (signal.aborted) return
      if (!id) {
        const hash = await crypto.subtle.digest('SHA-256', await file.arrayBuffer())
        const sha256 = Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('')
        const asset = await api<Asset>('/assets', {
          method: 'POST', token, key: row.key, signal,
          body: { kind, media_type: file.type, byte_size: file.size, sha256 },
        })
        id = asset.asset_id
        patch({ id })
      } else {
        const status = await api<Asset>('/assets/' + id, { signal })
        if (status.state === 'ready') {
          patch({ state: 'ready' })
          return
        }
      }
      const uploaded = await api<Asset>('/assets/' + id + '/content', {
        method: 'PUT', token, key: row.putKey, body: file, signal,
      })
      if (uploaded.state !== 'ready') throw new Error()
      patch({ state: 'ready' })
    } catch (err) {
      if (signal.aborted) return
      // A timeout may arrive after the object and its source have committed.
      if (id && !(err instanceof ApiError)) {
        const status = await api<Asset>('/assets/' + id, { signal }).catch(() => null)
        if (status?.state === 'ready') {
          patch({ state: 'ready' })
          return
        }
      }
      const invalid = err instanceof ApiError && [413, 415, 422].includes(err.status)
      patch({ state: 'failed', error: messageFor(err, invalid ? '图片无法读取，请换一张。' : '上传未完成') })
    } finally {
      controllers.current.delete(row.key)
    }
  }

  function add(files: File[]) {
    const keys = []
    let previous: Promise<void> | undefined
    for (const file of kind === 'cover' ? files.slice(0, 1) : files) {
      const row: Row = { file, key: crypto.randomUUID(), putKey: crypto.randomUUID(), state: 'saving' }
      if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type) || !file.size || file.size > 16 * 1024 ** 2) {
        row.state = 'failed'
        row.error = '请选择 16 MB 以内的 PNG、JPEG 或 WebP 图片。'
        row.file = undefined
      }
      setRows(items => [...items, row])
      keys.push(row.key)
      if (row.file) previous = upload(row, previous)
    }
    return keys
  }

  async function remove(row: Row) {
    if (row.state === 'saving') return
    if (row.file && row.id) {
      setRows(items => items.map(r => r.key === row.key ? { ...r, state: 'saving', error: '正在移除…' } : r))
      try {
        await api('/assets/' + row.id, { method: 'DELETE', key: row.key, token })
      } catch (err) {
        if (!(err instanceof ApiError && err.status === 404)) {
          setRows(items => items.map(r => r.key === row.key
            ? { ...r, state: 'cleanup', error: '未能完成清理，请再次移除。' } : r))
          return
        }
      }
    }
    setRows(items => items.filter(item => item.key !== row.key))
  }

  function committed() {
    setRows(items => items.map(r => r.state === 'ready' ? { ...r, file: undefined } : r))
  }

  return {
    rows, add, remove, retry: upload, committed,
    busy: rows.some(r => r.state === 'saving'), failed: rows.some(r => r.state === 'failed' || r.state === 'cleanup'),
    ids: rows.flatMap(r => r.id && r.state === 'ready' ? [r.id] : []),
  }
}

export function Uploads({ uploads, cover = false, disabled = false, insert }: {
  insert?: (files: File[]) => void
  uploads: ReturnType<typeof useUploads>; cover?: boolean; disabled?: boolean
}) {
  const label = cover ? '上传封面' : '添加图片'
  return (
    <div className="uploads">
      {uploads.rows.map((row, index) => (
        <div className="attachment" key={row.key}>
          {row.id && row.state === 'ready' &&
            <a href={imageUrl(row.id)} target="_blank" rel="noreferrer">
              <img src={imageUrl(row.id)} alt={cover ? '书籍封面' : '图片 ' + (index + 1)} />
            </a>}
          <small role="status">{row.error || (row.state === 'saving' ? '上传中…' : '已上传')}</small>
          {row.state === 'failed' && row.file &&
            <button type="button" className="quiet" disabled={disabled} onClick={() => uploads.retry(row)}>重试上传</button>}
          <button type="button" className="quiet" disabled={disabled || row.state === 'saving'}
            onClick={() => uploads.remove(row)}>移除</button>
        </div>
      ))}
      {(!cover || !uploads.rows.length) && (
        <label className="file-picker">
          <input type="file" aria-label={label} disabled={disabled} multiple={!cover} accept="image/jpeg,image/png,image/webp"
            onChange={e => { (insert ?? uploads.add)(Array.from(e.target.files ?? [])); e.target.value = '' }} />
          <span aria-hidden="true">＋</span>{label}
        </label>
      )}
    </div>
  )
}
