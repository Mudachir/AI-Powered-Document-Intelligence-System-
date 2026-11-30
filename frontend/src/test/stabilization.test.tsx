import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { BatchProvider } from '@/features/documents/batches'
import { useBatches } from '@/features/documents/batchContext'
import { ReviewDrawer } from '@/features/documents/ReviewDrawer'
import { getDocumentResults } from '@/api/documents'
import { API_BASE_URL } from '@/api/client'
import { server } from '@/mocks/server'
import type { DocumentResultsResponse } from '@/types/api'

function Monitor() {
  const { addBatch, monitored } = useBatches()
  return <><button onClick={() => addBatch({ batch_id: 'batch', job_id: 'job', total_documents: 1, documents: [{ document_id: 'doc', filename: 'synthetic.pdf', status: 'queued' }] })}>Start monitoring</button><p>{monitored.doc?.status?.status ?? 'unknown'}</p></>
}
function client() { return new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } }) }
function fixture(): DocumentResultsResponse {
  const extraction = { schema_version: '1.0' as const, document_id: 'doc', filename: 'synthetic.pdf', file_type: 'pdf', status: 'success' as const, invoices: [{ invoice_number: '001', invoice_date: null, supplier_name: 'Example', customer_name: null, subtotal: '100.00', tax: '10.00', total: '110.00', currency: 'USD', sources: [], issues: [], line_items: [] }], metrics: { processing_time_seconds: null, api_requests: 0, successful_requests: 0, failed_requests: 0, input_tokens: null, output_tokens: null, total_tokens: null }, warnings: [], errors: [] }
  return { document_id: 'doc', batch_id: 'batch', filename: 'synthetic.pdf', status: 'completed', validation_status: 'valid', revision: 1, extraction, original_extraction: structuredClone(extraction), validation: null, corrections: [] }
}
it('actually polls again and stops after a terminal response', async () => {
  let requests = 0
  server.use(http.get(`${API_BASE_URL}/documents/doc/status`, () => { requests++; return HttpResponse.json({ document_id: 'doc', batch_id: 'batch', filename: 'synthetic.pdf', file_type: 'pdf', status: requests === 1 ? 'queued' : 'completed', stage: null, attempt: 1, validation_status: null, created_at: '', updated_at: '', started_at: null, completed_at: null, error: null }) }))
  render(<QueryClientProvider client={client()}><BatchProvider><Monitor /></BatchProvider></QueryClientProvider>)
  fireEvent.click(screen.getByRole('button', { name: 'Start monitoring' }))
  expect(await screen.findByText('queued')).toBeInTheDocument()
  expect(await screen.findByText('completed', {}, { timeout: 7000 })).toBeInTheDocument()
  expect(requests).toBe(2)
}, 10000)

it('rejects malformed result responses safely', async () => {
  server.use(http.get(`${API_BASE_URL}/documents/doc/results`, () => HttpResponse.json({})))
  await expect(getDocumentResults('doc')).rejects.toThrow('invalid results')
})

it('cancels an in-flight status request when monitoring unmounts', async () => {
  let aborted = false; let started!: () => void
  const entered = new Promise<void>(resolve => { started = resolve })
  server.use(http.get(`${API_BASE_URL}/documents/doc/status`, async ({ request }) => {
    started()
    await new Promise<void>(resolve => { request.signal.addEventListener('abort', () => { aborted = true; resolve() }, { once: true }) })
    return HttpResponse.error()
  }))
  const view = render(<QueryClientProvider client={client()}><BatchProvider><Monitor /></BatchProvider></QueryClientProvider>)
  fireEvent.click(screen.getByRole('button', { name: 'Start monitoring' }))
  await entered; view.unmount(); await waitFor(() => expect(aborted).toBe(true))
})

it('invalidates affected siblings and preserves edits when saved results cannot be refreshed', async () => {
  let calls = 0
  server.use(http.patch(`${API_BASE_URL}/documents/doc/corrections`, () => { calls++; return HttpResponse.json({ document_id: 'doc', revision: 2, status: 'completed', validation_status: 'valid', correction_count: 1, validation_issue_count: 0, affected_document_ids: ['doc', 'sibling'] }) }), http.get(`${API_BASE_URL}/documents/doc/results`, () => HttpResponse.error()))
  const queryClient = client(); queryClient.setQueryData(['document-results', 'sibling'], fixture()); queryClient.setQueryData(['document-status', 'sibling'], { status: 'completed' })
  const user = userEvent.setup(); render(<QueryClientProvider client={queryClient}><ReviewDrawer result={fixture()} invoiceIndex={0} close={() => {}} /></QueryClientProvider>)
  await user.clear(screen.getByLabelText('Total')); await user.type(screen.getByLabelText('Total'), '111.00'); await user.type(screen.getByLabelText('Correction reason'), 'Checked')
  await user.click(screen.getByRole('button', { name: 'Save & Revalidate' }))
  expect(await screen.findByText(/Correction saved, but refreshed results are unavailable/)).toBeInTheDocument()
  expect(screen.getByLabelText('Total')).toHaveValue('111.00'); expect(screen.getByRole('button', { name: 'Save & Revalidate' })).toBeDisabled()
  expect(queryClient.getQueryState(['document-results', 'sibling'])?.isInvalidated).toBe(true)
  expect(queryClient.getQueryState(['document-status', 'sibling'])?.isInvalidated).toBe(true)
  expect(calls).toBe(1)
})

it('restores focus to the primary action when the empty-state upload trigger disappears', async () => {
  const { default: App } = await import('@/App'); const { MemoryRouter } = await import('react-router-dom'); const { File } = await import('node:buffer')
  const user = userEvent.setup(); render(<QueryClientProvider client={client()}><MemoryRouter><App /></MemoryRouter></QueryClientProvider>)
  const secondary = await screen.findByRole('button', { name: /^Upload documents$/ }); await user.click(secondary)
  fireEvent.change(screen.getByLabelText('Select documents'), { target: { files: [new File(['a'], 'synthetic.pdf')] } })
  await user.click(screen.getByRole('button', { name: 'Upload & Process (1)' }))
  await waitFor(() => expect(screen.getByRole('button', { name: /^Upload Documents$/ })).toHaveFocus())
})
