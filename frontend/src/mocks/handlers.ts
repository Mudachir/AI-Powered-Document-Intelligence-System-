import { http, HttpResponse } from 'msw'
import { API_BASE_URL } from '@/api/client'

export const handlers = [
  http.get(`${API_BASE_URL}/health`, () => HttpResponse.json({ status: 'ok' })),
  http.get(`${API_BASE_URL}/documents/search`, ({ request }) => {
    const params = new URL(request.url).searchParams
    return HttpResponse.json({ total: 0, limit: Number(params.get('limit') ?? 20), offset: Number(params.get('offset') ?? 0), documents: [] })
  }),
]
