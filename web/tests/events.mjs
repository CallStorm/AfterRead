import test from 'node:test'
import assert from 'node:assert/strict'
import { frames } from '../src/clients/events.ts'

test('split UTF-8, CRLF and coalesced events, ignore unfinished tail', async () => {
  const bytes = new TextEncoder().encode(': ping\r\ndata: {"delta":"荔枝"}\r\n\r\ndata: {"delta":"甲"}\n\ndata: {"delta":"乙"}\n\ndata: {"delta":"缺"}')
  for (let split = 1; split < bytes.length; split++) {
    const results = []
    for await (const frame of frames(new ReadableStream({
      start(c) { c.enqueue(bytes.slice(0, split)); c.enqueue(bytes.slice(split)); c.close() }
    }))) results.push(frame.delta)
    assert.deepEqual(results, ['荔枝','甲','乙'])
  }
})
