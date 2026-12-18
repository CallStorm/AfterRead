export type Readiness =
  | { state: 'ready' }
  | { state: 'unavailable'; reference?: string }

export async function checkReadiness(): Promise<Readiness> {
  try {
    const response = await fetch('/health/ready', {
      mode: 'same-origin',
      cache: 'no-store',
      signal: AbortSignal.timeout(6000),
    })
    if (response.status === 200 && (await response.text()) === '') return { state: 'ready' }
    if (response.headers.get('content-type')?.startsWith('application/problem+json')) {
      const { request_id } = await response.json()
      if (typeof request_id === 'string' && /^[0-9a-f]{8}-/i.test(request_id)) {
        return { state: 'unavailable', reference: request_id.slice(0, 8) }
      }
    }
  } catch {
    // A missing connection or invalid response has no trustworthy request ID.
  }
  return { state: 'unavailable' }
}

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, readonly reference?: string) {
    super(code)
  }
}

export async function api<T>(
  path: string,
  options: { method?: 'POST' | 'PUT' | 'DELETE'; token?: string; body?: unknown; key?: string; signal?: AbortSignal } = {},
): Promise<T> {
  const { method, token, body, signal } = options
  if (method && !token) throw new ApiError(403, 'CSRF_INVALID')
  const binary = body instanceof Blob
  const timeout = AbortSignal.timeout(binary ? 60000 : 15000)
  const response = await fetch('/api/v1' + path, {
    method: method ?? 'GET', credentials: 'same-origin', mode: 'same-origin',
    cache: 'no-store', redirect: 'error', signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    headers: {
      ...(token && { 'X-CSRF-Token': token }),
      ...(options.key && { 'Idempotency-Key': options.key }),
      ...(body !== undefined && { 'Content-Type': binary ? body.type : 'application/json' }),
    },
    body: binary ? body : body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (!response.ok) {
    const problem = await response.json().catch(() => null)
    const id = problem?.request_id
    throw new ApiError(response.status, problem?.code ?? 'REQUEST_FAILED',
      typeof id === 'string' && /^[0-9a-f]{8}-/i.test(id) ? id.slice(0, 8) : undefined)
  }
  if (response.status === 204) return undefined as T
  if (!response.headers.get('content-type')?.startsWith('application/json')) {
    throw new ApiError(502, 'INVALID_RESPONSE')
  }
  return response.json()
}

export function messageFor(error: unknown, fallback = '暂时无法完成，请稍后重试。') {
  if (!(error instanceof ApiError)) return fallback
  const message = error.status === 429 ? '尝试次数过多，请稍后再试。'
    : error.code === 'CSRF_INVALID' ? '登录状态已变化，请刷新页面。'
    : error.code === 'SESSION_EXPIRED' ? '登录已过期，请重新登录。'
    : fallback
  return error.reference ? message + '　请求编号 ' + error.reference : message
}
