import { http, HttpResponse } from 'msw'
import { API_BASE_URL } from '@/api/client'
import { fileError, MAX_FILES, MAX_FILE_SIZE, MAX_TOTAL_SIZE } from '@/features/documents/upload'
import type { CorrectionRequest, DocumentResultsResponse, DocumentStatusResponse, DocumentSummary, UploadResponse } from '@/types/api'

let documents: DocumentSummary[] = []
let statuses: Record<string, DocumentStatusResponse> = {}
let results: Record<string, DocumentResultsResponse> = {}
export function resetMockDocuments() { documents = []; statuses = {}; results = {} }
export function setMockDocumentResults(id: string, result: DocumentResultsResponse) {
  results[id] = structuredClone(result)
  documents = documents.map(doc => doc.document_id === id ? { ...doc, invoice_count: result.extraction?.invoices.length ?? 0, validation_issue_count: result.validation?.issue_count ?? 0 } : doc)
}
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
      const extension = file.name.split('.').pop()?.toLowerCase() ?? ''
      const file_type = extension === 'jpg' ? 'jpeg' : extension === 'tif' ? 'tiff' : extension
      return { document_id: crypto.randomUUID(), batch_id, filename: file.name, file_type, file_size: file.size, status: 'queued', validation_status: null, invoice_count: 0, validation_issue_count: 0, attempt: 0, created_at: now, updated_at: now }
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
  http.get(`${API_BASE_URL}/documents/:id/results`, ({ params }) => {
    const id = String(params.id); if (!statuses[id]) return error(404, 'NOT_FOUND', 'Document not found.')
    if (!['completed', 'partial_success'].includes(statuses[id].status) || !results[id]) return error(409, 'RESULTS_UNAVAILABLE', 'Results unavailable.')
    return HttpResponse.json(results[id])
  }),
  http.patch(`${API_BASE_URL}/documents/:id/corrections`, async ({ params, request }) => {
    const id = String(params.id); const result = results[id]
    if (!statuses[id]) return error(404, 'NOT_FOUND', 'Document not found.')
    if (!result || !result.extraction || !['completed', 'partial_success'].includes(statuses[id].status)) return error(409, 'CORRECTION_UNAVAILABLE', 'Correction unavailable.')
    const body = await request.json() as CorrectionRequest
    if (body.revision !== result.revision) return error(409, 'REVISION_CONFLICT', 'Result revision changed.')
    const invoice = result.extraction.invoices[body.invoice_index]
    if (!invoice || !body.reason?.trim() || (!body.approve && !Object.keys(body.fields ?? {}).length && !(body.line_item_updates ?? []).length)) return error(422, 'VALIDATION_ERROR', 'Invalid correction.')
    if ((body.line_item_updates ?? []).some(line => !invoice.line_items[line.line_item_index])) return error(422, 'VALIDATION_ERROR', 'Invalid line item.')
    const changes: Record<string, { previous: unknown; new: unknown }> = {}
    for (const [key, value] of Object.entries(body.fields ?? {})) { const previous = invoice[key as keyof typeof invoice]; if (previous !== value) changes[key] = { previous, new: value } }
    for (const line of body.line_item_updates ?? []) for (const [key, value] of Object.entries(line.fields)) { const item = invoice.line_items[line.line_item_index]; const previous = item[key as keyof typeof item]; if (previous !== value) changes[`line_items.${line.line_item_index}.${key}`] = { previous, new: value } }
    if (!Object.keys(changes).length && !body.approve) return error(422, 'VALIDATION_ERROR', 'No changes.')
    const validation = result.validation?.invoices.find(item => item.invoice_index === body.invoice_index)
    if (body.approve && (!result.validation || result.validation.extraction_status !== 'success' || result.validation.issues.length || !validation || validation.issues.length)) return error(409, 'APPROVAL_BLOCKED', 'Resolve validation issues before approval.')
    Object.assign(invoice, body.fields ?? {})
    for (const line of body.line_item_updates ?? []) Object.assign(invoice.line_items[line.line_item_index], line.fields)
    result.revision += 1
    const previousApproval = result.approvals?.filter(item => item.invoice_index === body.invoice_index).at(-1)
    if (Object.keys(changes).length && previousApproval?.approved && !body.approve) (result.approvals ??= []).push({ invoice_index: body.invoice_index, revision: result.revision, reviewed_revision: previousApproval.reviewed_revision, approved: false, changed_at: new Date().toISOString(), reason: 'Invoice data or validation changed' })
    if (Object.keys(changes).length) result.corrections.push({ revision: result.revision, changed_at: new Date().toISOString(), invoice_index: body.invoice_index, line_item_indexes: (body.line_item_updates ?? []).map(item => item.line_item_index), reason: body.reason, changes })
    if (body.approve) (result.approvals ??= []).push({ invoice_index: body.invoice_index, revision: result.revision, reviewed_revision: result.revision, approved: true, changed_at: new Date().toISOString(), reason: body.reason })
    return HttpResponse.json({ document_id: id, revision: result.revision, status: result.status, validation_status: result.validation_status, correction_count: result.corrections.length, validation_issue_count: result.validation?.issue_count ?? 0, affected_document_ids: [id] })
  }),
  http.post(`${API_BASE_URL}/documents/:id/reprocess`, ({ params }) => {
    const id = String(params.id); const status = statuses[id]
    if (!status) return error(404, 'NOT_FOUND', 'Document not found.')
    if (!['failed', 'partial_success'].includes(status.status)) return error(409, 'REPROCESS_UNAVAILABLE', 'Document cannot be reprocessed.')
    if (results[id]?.corrections.length) return error(409, 'CORRECTIONS_EXIST', 'Document has corrections.')
    setMockDocumentStatus(id, { status: 'queued', stage: null, attempt: status.attempt + 1, error: null })
    return HttpResponse.json({ document_id: id, batch_id: status.batch_id, job_id: crypto.randomUUID(), status: 'queued', attempt: statuses[id].attempt }, { status: 202 })
  }),
  http.get(`${API_BASE_URL}/documents/search`, ({ request }) => {
    const params = new URL(request.url).searchParams
    if (params.get('mode') === 'semantic') return error(503, 'SEMANTIC_UNAVAILABLE', 'Semantic search is not simulated in mock mode.')
    const rawType = params.get('file_type')?.trim().toLowerCase().replace(/^\./, '')
    const type = rawType === 'jpg' ? 'jpeg' : rawType === 'tif' ? 'tiff' : rawType
    const keyword = params.get('q')?.trim().toLowerCase() ?? ''
    const matching = documents.filter(doc => {
      const invoices = results[doc.document_id]?.extraction?.invoices ?? []
      const terms = [doc.filename, ...invoices.flatMap(invoice => [invoice.invoice_number, invoice.supplier_name, invoice.customer_name, ...invoice.line_items.map(line => line.description)])]
      return (!params.get('status') || doc.status === params.get('status')) && (!params.get('validation_status') || doc.validation_status === params.get('validation_status')) && (!params.get('batch_id') || doc.batch_id === params.get('batch_id')) && (!type || doc.file_type === type) && (!keyword || terms.some(term => term?.toLowerCase().includes(keyword)))
    }).sort((a, b) => b.created_at.localeCompare(a.created_at) || a.document_id.localeCompare(b.document_id))
    const limit = Number(params.get('limit') ?? 20); const offset = Number(params.get('offset') ?? 0)
    return HttpResponse.json({ total: matching.length, limit, offset, documents: matching.slice(offset, offset + limit) })
  }),
]
