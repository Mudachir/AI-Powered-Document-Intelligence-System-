import { apiRequest } from './client'
import type { CorrectionRequest, CorrectionResponse, DocumentResultsResponse, DocumentSearchParams, DocumentSearchResponse, DocumentStatusResponse, ReprocessResponse, UploadResponse } from '@/types/api'

export async function uploadDocuments(files: File[], headerSheetsByIndex?: Record<string, string[]>, signal?: AbortSignal) {
  const body = new FormData()
  files.forEach((file) => body.append('files', file))
  if (headerSheetsByIndex !== undefined) body.append('header_sheets_by_index', JSON.stringify(headerSheetsByIndex))
  const result = await apiRequest<UploadResponse>('documents/upload', { method: 'POST', body, signal })
  if (!result || typeof result.batch_id !== 'string' || !result.batch_id || typeof result.job_id !== 'string' || !result.job_id || !Number.isInteger(result.total_documents) || !Array.isArray(result.documents) || result.total_documents !== files.length || result.total_documents !== result.documents.length || result.documents.some(item => !item || typeof item.document_id !== 'string' || !item.document_id || typeof item.filename !== 'string' || !['queued', 'processing', 'completed', 'partial_success', 'failed'].includes(item.status)) || new Set(result.documents.map(item => item.document_id)).size !== result.documents.length) throw new Error('The document service returned an invalid upload response.')
  return result
}
export async function searchDocuments(query: DocumentSearchParams = {}, signal?: AbortSignal) {
  const result = await apiRequest<DocumentSearchResponse>('documents/search', { query: { ...query }, signal })
  if (!result || !Number.isInteger(result.total) || result.total < 0 || !Array.isArray(result.documents)) throw new Error('The document service returned an invalid search response.')
  return result
}
export async function getDocumentStatus(id: string, signal?: AbortSignal) {
  const result = await apiRequest<DocumentStatusResponse>(`documents/${encodeURIComponent(id)}/status`, { signal })
  if (!result || result.document_id !== id || !['queued', 'processing', 'completed', 'partial_success', 'failed'].includes(result.status) || ![null, 'document_processing', 'ai_extraction', 'financial_validation'].includes(result.stage) || ![null, 'valid', 'requires_review', 'not_validated'].includes(result.validation_status) || !Number.isInteger(result.attempt)) throw new Error('The document service returned an invalid status response.')
  return result
}
export async function getDocumentResults(id: string, signal?: AbortSignal) {
  const result = await apiRequest<DocumentResultsResponse>(`documents/${encodeURIComponent(id)}/results`, { signal })
  if (!result || result.document_id !== id || !Array.isArray(result.corrections) || !Number.isInteger(result.revision) || (result.extraction !== null && (!result.extraction || !Array.isArray(result.extraction.invoices))) || (result.original_extraction !== null && (!result.original_extraction || !Array.isArray(result.original_extraction.invoices))) || (result.validation !== null && (!result.validation || !Array.isArray(result.validation.invoices) || !Array.isArray(result.validation.issues)))) throw new Error('The document service returned invalid results.')
  return result
}
export const correctDocument = (id: string, body: CorrectionRequest, signal?: AbortSignal) => apiRequest<CorrectionResponse>(`documents/${encodeURIComponent(id)}/corrections`, { method: 'PATCH', body, signal })
export const reprocessDocument = (id: string, signal?: AbortSignal) => apiRequest<ReprocessResponse>(`documents/${encodeURIComponent(id)}/reprocess`, { method: 'POST', signal })
