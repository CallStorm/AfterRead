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
