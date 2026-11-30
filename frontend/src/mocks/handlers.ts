import { http, HttpResponse } from 'msw'
import { API_BASE_URL } from '@/api/client'
import { fileError, MAX_FILES, MAX_FILE_SIZE, MAX_TOTAL_SIZE } from '@/features/documents/upload'
import type { DocumentStatusResponse, DocumentSummary, UploadResponse } from '@/types/api'

let documents: DocumentSummary[] = []
let statuses: Record<string, DocumentStatusResponse> = {}
export function resetMockDocuments() { documents = []; statuses = {} }
/** Explicit transitions are test controls; mock documents never advance on timers. */
export function setMockDocumentStatus(id: string, changes: Partial<DocumentStatusResponse>) {
  if (!statuses[id]) throw new Error('Unknown mock document')
  statuses[id] = { ...statuses[id], ...changes, document_id: id }
  documents = documents.map(doc => doc.document_id === id ? { ...doc, status: statuses[id].status, validation_status: statuses[id].validation_status, attempt: statuses[id].attempt, updated_at: statuses[id].updated_at } : doc)
}
const error = (status: number, code: string, message: string) => HttpResponse.json({ error: { code, message } }, { status })
export const handlers = [
  http.get(`${API_BASE_URL}/health`, () => HttpResponse.json({ status: 'ok' })),
  http.post(`${API_BASE_URL}/documents/upload`, async ({ request }) => {
    let data: FormData
    try { data = await request.formData() } catch { return error(422, 'VALIDATION_ERROR', 'Invalid multipart request.') }
    const files = data.getAll('files')
    if (!files.length || files.some(file => typeof file === 'string')) return error(422, 'VALIDATION_ERROR', 'Files are required.')
    if (files.length > MAX_FILES || files.reduce((sum, file) => sum + (typeof file === 'string' ? 0 : file.size), 0) > MAX_TOTAL_SIZE) return error(413, 'UPLOAD_LIMIT_EXCEEDED', 'Upload limit exceeded.')
    for (const file of files) {
      if (typeof file === 'string') continue
      const issue = fileError(file)
      if (issue) return error(file.size === 0 ? 400 : file.size > MAX_FILE_SIZE ? 413 : 415, 'INVALID_UPLOAD', issue)
    }
    const batch_id = crypto.randomUUID(); const now = new Date().toISOString()
    const added: DocumentSummary[] = files.map(file => {
      if (typeof file === 'string') throw new Error('Invalid file')
      return { document_id: crypto.randomUUID(), batch_id, filename: file.name, file_type: file.name.split('.').pop()?.toLowerCase() ?? null, file_size: file.size, status: 'queued', validation_status: null, invoice_count: 0, validation_issue_count: 0, attempt: 0, created_at: now, updated_at: now }
    })
    documents = [...added, ...documents]
    for (const doc of added) statuses[doc.document_id] = { document_id: doc.document_id, batch_id: doc.batch_id, filename: doc.filename, file_type: doc.file_type, status: doc.status, stage: null, attempt: 0, validation_status: null, created_at: now, updated_at: now, started_at: null, completed_at: null, error: null }
    const response: UploadResponse = { batch_id, job_id: crypto.randomUUID(), total_documents: added.length, documents: added.map(({ document_id, filename, status }) => ({ document_id, filename, status })) }
    return HttpResponse.json(response, { status: 202 })
  }),
  http.get(`${API_BASE_URL}/documents/:id/status`, ({ params }) => {
    const item = statuses[String(params.id)]
    return item ? HttpResponse.json(item) : error(404, 'NOT_FOUND', 'Document not found.')
  }),
  http.get(`${API_BASE_URL}/documents/search`, ({ request }) => {
    const params = new URL(request.url).searchParams
    const matching = documents.filter(doc => (!params.get('status') || doc.status === params.get('status')) && (!params.get('validation_status') || doc.validation_status === params.get('validation_status')) && (!params.get('batch_id') || doc.batch_id === params.get('batch_id')) && (!params.get('file_type') || doc.file_type === params.get('file_type')) && (!params.get('q') || doc.filename.toLowerCase().includes(params.get('q')!.trim().toLowerCase())))
    const limit = Number(params.get('limit') ?? 20); const offset = Number(params.get('offset') ?? 0)
    return HttpResponse.json({ total: matching.length, limit, offset, documents: matching.slice(offset, offset + limit) })
  }),
]
