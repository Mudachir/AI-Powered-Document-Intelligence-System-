export class ApiError extends Error {
  constructor(message: string, public readonly status?: number, public readonly code?: string) {
    super(message)
    this.name = 'ApiError'
  }
}

export function resolveApiBaseUrl(value: string, origin: string) {
  return new URL(value, origin).href.replace(/\/+$/, '')
}
export const API_BASE_URL = resolveApiBaseUrl(import.meta.env.VITE_API_BASE_URL || '/api', window.location.origin)

type RequestOptions = { method?: 'GET' | 'POST' | 'PATCH'; body?: object | FormData; query?: Record<string, string | number | undefined>; signal?: AbortSignal }

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const url = new URL(`${API_BASE_URL}/${path.replace(/^\/+/, '')}`)
  for (const [key, value] of Object.entries(options.query ?? {})) {
    if (value !== undefined) url.searchParams.set(key, String(value))
  }
  const headers = new Headers({ Accept: 'application/json' })
  let body: BodyInit | undefined
  if (options.body instanceof FormData) body = options.body
  else if (options.body !== undefined) { headers.set('Content-Type', 'application/json'); body = JSON.stringify(options.body) }
  let response: Response
  try { response = await fetch(url, { method: options.method ?? 'GET', headers, body, signal: options.signal }) }
  catch (error) {
    if (error instanceof Error && error.name === 'AbortError') throw error
    throw new ApiError('Unable to connect to the document service.')
  }
  let data: unknown
  try { data = await response.json() } catch { throw new ApiError('The document service returned an invalid response.', response.status) }
  if (!response.ok) {
    const envelope = data && typeof data === 'object' && 'error' in data ? data.error : null
    const code = envelope && typeof envelope === 'object' && 'code' in envelope && typeof envelope.code === 'string' ? envelope.code : undefined
    // Backend messages and validation payloads may contain user data; expose a stable message.
    throw new ApiError(response.status === 422 ? 'The request could not be validated.' : 'The document service could not complete the request.', response.status, code)
  }
  return data as T
}
