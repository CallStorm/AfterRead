type Frame = { type: string; delta?: string; name?: string; value?: { round?: number } }

export async function* frames(body: ReadableStream<Uint8Array>): AsyncGenerator<Frame> {
  const reader = body.getReader()
  const decoder = new TextDecoder('utf-8', { fatal: true })
  let pending = ''
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      pending += decoder.decode(value, { stream: true })
      for (;;) {
        const end = /\r?\n\r?\n/.exec(pending)
        if (!end) break
        const data = pending.slice(0, end.index).split(/\r?\n/).filter(s => s.startsWith('data:'))
          .map(s => s.slice(5).trimStart()).join('\n')
        pending = pending.slice(end.index + end[0].length)
        if (data) yield JSON.parse(data)
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}

export async function streamRun(id: string, token: string, signal: AbortSignal, receive: (frame: Frame) => void) {
  const response = await fetch('/api/v1/ai-runs/' + id + '/stream', {
    method: 'POST', mode: 'same-origin', credentials: 'same-origin', redirect: 'error', cache: 'no-store',
    signal, headers: { 'X-CSRF-Token': token, Accept: 'text/event-stream' },
  })
  if (!response.ok || !response.body || !response.headers.get('content-type')?.startsWith('text/event-stream')) {
    throw new Error('STREAM_UNAVAILABLE')
  }
  for await (const event of frames(response.body)) {
    if (event.type === 'RUN_FINISHED' || event.type === 'RUN_ERROR') return
    receive(event)
  }
}
