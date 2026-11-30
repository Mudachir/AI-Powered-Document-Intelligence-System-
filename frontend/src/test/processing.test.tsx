import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { File as NodeFile } from 'node:buffer'
import { http, HttpResponse } from 'msw'
import App from '@/App'
import { API_BASE_URL, resolveApiBaseUrl } from '@/api/client'
import { getDocumentStatus, searchDocuments, uploadDocuments } from '@/api/documents'
import { setMockDocumentStatus } from '@/mocks/handlers'
import { server } from '@/mocks/server'
import { aggregateBatch, aggregateStage, isTerminal, statusPollInterval, type MonitoredDocument } from '@/features/documents/processingAggregation'
import type { DocumentStatusResponse, ProcessingStatus } from '@/types/api'

function item(status?: ProcessingStatus, stage: DocumentStatusResponse['stage'] = null): MonitoredDocument {
  const initial = { document_id: '1', filename: 'invoice.pdf', status: 'queued' as const }
  return { initial, unavailable: false, status: status ? { ...initial, batch_id: 'batch', status, stage, file_type: 'pdf', attempt: 1, validation_status: null, created_at: '', updated_at: '', started_at: null, completed_at: null, error: null } : undefined }
}
describe('processing aggregation', () => {
  it('requires verified terminal states and distinguishes mixed and failed batches', () => {
    expect(aggregateBatch([item('completed'), item()]).terminal).toBe(false)
    expect(aggregateBatch([item('completed'), item('processing')]).terminal).toBe(false)
    expect(aggregateBatch([item('completed'), item('failed')])).toMatchObject({ terminal: true, label: 'Finished with issues', completed: 1, failed: 1 })
    expect(aggregateBatch([item('failed')]).label).toBe('Failed')
    expect(aggregateBatch([item('partial_success')]).label).toBe('Finished with issues')
    expect(['completed', 'failed', 'partial_success'].every(isTerminal)).toBe(true)
  })
  it('does not infer successful stage completion from a later stage or a failure', () => {
    expect(aggregateStage([item('processing', 'financial_validation')], 'ai_extraction').label).toBe('Status unavailable')
    expect(aggregateStage([item('completed')], 'financial_validation')).toMatchObject({ label: 'Completed', successful: 1 })
    expect(aggregateStage([item('failed')], 'document_processing')).toMatchObject({ label: 'Finished with issues', successful: 0 })
    expect(aggregateStage([item('processing', 'ai_extraction')], 'ai_extraction').label).toBe('In progress')
  })
  it('keeps review separate from successful processing', () => {
    const document = item('completed'); document.status!.validation_status = 'requires_review'
    expect(aggregateBatch([document])).toMatchObject({ label: 'Completed', completed: 1 })
  })
  it('does not report a stale terminal result as confirmed after a status error', () => {
    const document = item('completed'); document.unavailable = true
    expect(aggregateBatch([document])).toMatchObject({ terminal: false, label: 'Status temporarily unavailable' })
  })
  it('stops routine polling only for terminal states', () => {
    expect(statusPollInterval()).toBe(2500)
    expect(statusPollInterval('queued')).toBe(2500)
    expect(statusPollInterval('processing')).toBe(2500)
    for (const status of ['completed', 'partial_success', 'failed']) expect(statusPollInterval(status)).toBe(false)
  })
})
describe('status API and monitoring', () => {
  it('updates mock search and status from explicit transitions', async () => {
    const batch = await uploadDocuments([new NodeFile(['test'], 'invoice.pdf') as File]); const id = batch.documents[0].document_id
    expect((await getDocumentStatus(id)).status).toBe('queued')
    setMockDocumentStatus(id, { status: 'processing', stage: 'ai_extraction', attempt: 1 })
    expect((await getDocumentStatus(id)).stage).toBe('ai_extraction')
    expect((await searchDocuments({ status: 'processing' })).total).toBe(1)
    setMockDocumentStatus(id, { status: 'completed', stage: null, validation_status: 'requires_review' })
    expect((await searchDocuments({ validation_status: 'requires_review' })).total).toBe(1)
    await expect(getDocumentStatus('missing')).rejects.toMatchObject({ status: 404 })
  })
  it('starts monitoring after upload and refreshes summary for a terminal transition', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
    render(<QueryClientProvider client={client}><MemoryRouter><App /></MemoryRouter></QueryClientProvider>)
    const user = userEvent.setup(); await user.click(screen.getByRole('button', { name: 'Upload Documents' }))
    const dialog = screen.getByRole('dialog'); fireEvent.change(within(dialog).getByLabelText('Select documents'), { target: { files: [new NodeFile(['x'], 'monitor.pdf')] } })
    await user.click(within(dialog).getByRole('button', { name: 'Upload & Process (1)' }))
    await screen.findByText('monitor.pdf')
    const query = await waitFor(() => { const found = client.getQueryCache().findAll({ queryKey: ['document-status'] }); expect(found).toHaveLength(1); return found[0] })
    const id = String(query.queryKey[1]); await waitFor(() => expect(query.state.data).toBeDefined())
    setMockDocumentStatus(id, { status: 'completed', stage: null, attempt: 1, validation_status: 'requires_review' })
    await client.refetchQueries({ queryKey: ['document-status', id] })
    expect(await screen.findByText('Validation: 0 valid · 1 require review · 0 unavailable or not validated.')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByLabelText('Document summary')).toHaveTextContent('Completed1'))
  })
  it('reports a status request failure without changing the processing outcome', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
    server.use(http.get(`${API_BASE_URL}/documents/:id/status`, () => HttpResponse.error()))
    render(<QueryClientProvider client={client}><MemoryRouter><App /></MemoryRouter></QueryClientProvider>)
    const user = userEvent.setup(); await user.click(screen.getByRole('button', { name: 'Upload Documents' }))
    const dialog = screen.getByRole('dialog'); fireEvent.change(within(dialog).getByLabelText('Select documents'), { target: { files: [new NodeFile(['x'], 'queued.pdf')] } })
    await user.click(within(dialog).getByRole('button', { name: 'Upload & Process (1)' }))
    expect(await screen.findByText('Status temporarily unavailable', {}, { timeout: 4000 })).toBeInTheDocument()
    expect(screen.getByText(/queued · status unavailable/)).toBeInTheDocument()
    server.resetHandlers()
    await user.click(screen.getByRole('button', { name: 'Retry status checks' }))
    await waitFor(() => expect(screen.queryByText('Status temporarily unavailable')).not.toBeInTheDocument())
    expect(screen.getByText(/queued · attempt 0/)).toBeInTheDocument()
  })
})
it('resolves relative and absolute API bases', () => {
  expect(resolveApiBaseUrl('/api/', 'http://localhost:5173')).toBe('http://localhost:5173/api')
  expect(resolveApiBaseUrl('http://example.test/api/', 'http://localhost')).toBe('http://example.test/api')
})
