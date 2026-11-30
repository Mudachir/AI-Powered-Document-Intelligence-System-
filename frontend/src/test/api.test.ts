import { http, HttpResponse } from 'msw'
import { API_BASE_URL, ApiError, apiRequest } from '@/api/client'
import { getHealth } from '@/api/health'
import { searchDocuments, uploadDocuments } from '@/api/documents'
import { server } from '@/mocks/server'

describe('API and mocks', () => {
  it('uses the configured API base and parses health JSON', async () => {
    expect(API_BASE_URL).toBe(`${window.location.origin}/api`)
    await expect(getHealth()).resolves.toEqual({ status: 'ok' })
  })

  it('encodes search parameters and returns pagination', async () => {
    let query = ''
    server.use(http.get(`${API_BASE_URL}/documents/search`, ({ request }) => {
      query = new URL(request.url).search
      return HttpResponse.json({ total: 0, limit: 5, offset: 2, documents: [] })
    }))
    await expect(searchDocuments({ q: 'blue & green', limit: 5, offset: 2 })).resolves.toEqual({ total: 0, limit: 5, offset: 2, documents: [] })
    expect(query).toContain('q=blue+%26+green')
  })

  it('resets overridden handlers between tests', async () => {
    await expect(searchDocuments()).resolves.toEqual({ total: 0, limit: 20, offset: 0, documents: [] })
  })

  it('sanitizes backend and validation errors', async () => {
    server.use(http.get(`${API_BASE_URL}/health`, () => HttpResponse.json({ error: { code: 'FAIL', message: 'sensitive path' } }, { status: 500 })))
    await expect(getHealth()).rejects.toMatchObject({ name: 'ApiError', status: 500, code: 'FAIL', message: 'The document service could not complete the request.' })
    server.use(http.get(`${API_BASE_URL}/health`, () => HttpResponse.json({ detail: [{ msg: 'sensitive' }] }, { status: 422 })))
    await expect(getHealth()).rejects.toMatchObject({ status: 422, message: 'The request could not be validated.' })
  })

  it('handles network and invalid JSON responses', async () => {
    server.use(http.get(`${API_BASE_URL}/health`, () => HttpResponse.error()))
    await expect(getHealth()).rejects.toThrow('Unable to connect')
    server.use(http.get(`${API_BASE_URL}/health`, () => new HttpResponse('not json')))
    await expect(getHealth()).rejects.toThrow('invalid response')
  })

  it('sends multipart without an explicit content type and forwards the signal', async () => {
    const signal = new AbortController().signal
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({ batch_id: 'b', job_id: 'j', total_documents: 1, documents: [{ document_id: 'd', filename: 'sample.pdf', status: 'queued' }] }), { status: 202 }))
    await uploadDocuments([new File(['hello'], 'sample.pdf')], undefined, signal)
    const init = fetchSpy.mock.calls[0][1]
    expect(init?.body).toBeInstanceOf(FormData)
    expect(new Headers(init?.headers).has('Content-Type')).toBe(false)
    expect(init?.signal).toBe(signal)
    fetchSpy.mockRestore()
  })

  it('detects unhandled requests instead of silently mocking them', async () => {
    await expect(apiRequest('unknown')).rejects.toBeInstanceOf(ApiError)
  })
})
