import { apiRequest } from './client'
import type { CorrectionRequest, CorrectionResponse, DocumentResultsResponse, DocumentSearchParams, DocumentSearchResponse, DocumentStatusResponse, ReprocessResponse, UploadResponse } from '@/types/api'

export function uploadDocuments(files: File[], headerSheetsByIndex?: Record<string, string[]>, signal?: AbortSignal) {
  const body = new FormData()
  files.forEach((file) => body.append('files', file))
  if (headerSheetsByIndex !== undefined) body.append('header_sheets_by_index', JSON.stringify(headerSheetsByIndex))
  return apiRequest<UploadResponse>('documents/upload', { method: 'POST', body, signal })
}
export const searchDocuments = (query: DocumentSearchParams = {}, signal?: AbortSignal) => apiRequest<DocumentSearchResponse>('documents/search', { query: { ...query }, signal })
export const getDocumentStatus = (id: string, signal?: AbortSignal) => apiRequest<DocumentStatusResponse>(`documents/${encodeURIComponent(id)}/status`, { signal })
export const getDocumentResults = (id: string, signal?: AbortSignal) => apiRequest<DocumentResultsResponse>(`documents/${encodeURIComponent(id)}/results`, { signal })
export const correctDocument = (id: string, body: CorrectionRequest, signal?: AbortSignal) => apiRequest<CorrectionResponse>(`documents/${encodeURIComponent(id)}/corrections`, { method: 'PATCH', body, signal })
export const reprocessDocument = (id: string, signal?: AbortSignal) => apiRequest<ReprocessResponse>(`documents/${encodeURIComponent(id)}/reprocess`, { method: 'POST', signal })
