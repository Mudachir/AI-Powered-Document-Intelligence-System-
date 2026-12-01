import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { File as NodeFile } from 'node:buffer'
import App from '@/App'
import { setMockDocumentResults, setMockDocumentStatus } from '@/mocks/handlers'
import { buildCorrection, makeDraft } from '@/features/documents/correctionPayload'
import { ReviewDrawer } from '@/features/documents/ReviewDrawer'
import { API_BASE_URL } from '@/api/client'
import { server } from '@/mocks/server'
import { http, HttpResponse } from 'msw'
import type { DocumentResultsResponse, ExtractedInvoice } from '@/types/api'

const invoice: ExtractedInvoice = { invoice_number: '0001', invoice_date: null, supplier_name: 'Supplier', customer_name: null, subtotal: '100.000000000000001', tax: '10.00', total: '110.00', currency: 'EUR', sources: [], issues: [], line_items: [{ description: 'Service', quantity: '2', unit_price: '50.00', amount: '100.00', sources: [], issues: [] }] }
function fixture(id: string, batch: string): DocumentResultsResponse {
  const extraction = { schema_version: '1.0' as const, document_id: id, filename: 'invoice.pdf', file_type: 'pdf', status: 'success' as const, invoices: [structuredClone(invoice), { ...structuredClone(invoice), invoice_number: null }], metrics: { processing_time_seconds: null, api_requests: 1, successful_requests: 1, failed_requests: 0, input_tokens: null, output_tokens: null, total_tokens: null }, warnings: [], errors: [] }
  return { document_id: id, batch_id: batch, filename: 'invoice.pdf', status: 'completed', validation_status: 'valid', revision: 1, original_extraction: structuredClone(extraction), extraction, validation: null, corrections: [] }
}
describe('corrections', () => {
  it('submits an individual approval and shows the confirmed status', async () => {
    const data = fixture('doc', 'batch')
    data.validation = { document_id: 'doc', filename: 'invoice.pdf', file_type: 'pdf', extraction_status: 'success', invoices: data.extraction!.invoices.map((item, index) => ({ invoice_index: index, invoice: item, issues: [], status: 'valid', requires_manual_review: false, issue_count: 0 })), issues: [], metrics: data.extraction!.metrics, warnings: [], errors: [], invoice_count: 2, status: 'valid', requires_manual_review: false, issue_count: 0 }
    let submitted: unknown
    server.use(http.patch(`${API_BASE_URL}/documents/doc/corrections`, async ({ request }) => {
      submitted = await request.json()
      data.revision = 2
      data.approvals = [{ invoice_index: 0, revision: 2, reviewed_revision: 2, approved: true, changed_at: '2026-01-01T00:00:00Z', reason: 'Reviewed' }]
      return HttpResponse.json({ document_id: 'doc', revision: 2, status: 'completed', validation_status: 'valid', correction_count: 0, validation_issue_count: 0, affected_document_ids: ['doc'] })
    }), http.get(`${API_BASE_URL}/documents/doc/results`, () => HttpResponse.json(data)))
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
    const user = userEvent.setup()
    render(<QueryClientProvider client={client}><ReviewDrawer result={data} invoiceIndex={0} close={() => {}} /></QueryClientProvider>)
    expect(screen.getByRole('button', { name: 'Approve invoice' })).toBeDisabled()
    await user.type(screen.getByLabelText('Correction reason'), 'Reviewed')
    await user.click(screen.getByRole('button', { name: 'Approve invoice' }))
    expect(await screen.findByText('Invoice approval: Approved')).toBeInTheDocument()
    expect(submitted).toEqual({ revision: 1, invoice_index: 0, reason: 'Reviewed', approve: true })
  })
  it('blocks approval when validation is unavailable', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
    const user = userEvent.setup()
    render(<QueryClientProvider client={client}><ReviewDrawer result={fixture('doc', 'batch')} invoiceIndex={0} close={() => {}} /></QueryClientProvider>)
    await user.type(screen.getByLabelText('Correction reason'), 'Reviewed')
    expect(screen.getByRole('button', { name: 'Approve invoice' })).toBeDisabled()
  })
  it('creates only changed fields with exact decimal strings and explicit null', () => {
    const draft = makeDraft(invoice); draft.fields.total = '110.000000000000001'; draft.fields.customer_name = 'Client'; draft.fields.supplier_name = null; draft.lines[0].quantity = '2.50'
    expect(buildCorrection(invoice, draft, 4, 2, ' checked ')).toEqual({ revision: 4, invoice_index: 2, fields: { supplier_name: null, customer_name: 'Client', total: '110.000000000000001' }, line_item_updates: [{ line_item_index: 0, fields: { quantity: '2.50' } }], reason: 'checked' })
    expect(buildCorrection(invoice, makeDraft(invoice), 1, 0, 'x')).toBeNull()
  })
  it('loads terminal batch invoices, saves a correction and keeps original values', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
    render(<QueryClientProvider client={client}><MemoryRouter><App /></MemoryRouter></QueryClientProvider>)
    const user = userEvent.setup(); await user.click(screen.getByRole('button', { name: 'Upload Documents' }))
    const dialog = screen.getByRole('dialog'); fireEvent.change(within(dialog).getByLabelText('Select documents'), { target: { files: [new NodeFile(['x'], 'invoice.pdf')] } })
    await user.click(within(dialog).getByRole('button', { name: 'Upload & Process (1)' }))
    const query = await waitFor(() => { const found = client.getQueryCache().findAll({ queryKey: ['document-status'] }); expect(found).toHaveLength(1); return found[0] })
    await waitFor(() => expect(query.state.data).toBeDefined())
    const status = query.state.data as { document_id: string; batch_id: string }
    setMockDocumentResults(status.document_id, fixture(status.document_id, status.batch_id))
    setMockDocumentStatus(status.document_id, { status: 'completed', stage: null, validation_status: 'valid', attempt: 1 })
    await client.refetchQueries({ queryKey: ['document-status', status.document_id] })
    expect(await screen.findAllByText('100.000000000000001')).toHaveLength(2)
    const edits = screen.getAllByRole('button', { name: 'Edit' }); expect(edits).toHaveLength(2); await user.click(edits[0])
    const drawer = screen.getByRole('dialog', { name: 'Review extracted data' }); expect(within(drawer).getByLabelText('Invoice number')).toHaveValue('0001')
    const total = within(drawer).getByLabelText('Total'); await user.clear(total); await user.type(total, '111.00')
    const supplier = within(drawer).getByLabelText('Supplier name'); await user.clear(supplier); await user.type(supplier, 'Corrected Supplier')
    await user.type(within(drawer).getByLabelText('Correction reason'), 'Verified')
    server.use(http.get(`${API_BASE_URL}/documents/:id/status`, () => HttpResponse.error()))
    await client.refetchQueries({ queryKey: ['document-status', status.document_id] })
    expect(await within(drawer).findByText(/saving is paused/)).toBeInTheDocument()
    expect(within(drawer).getByLabelText('Total')).toHaveValue('111.00')
    expect(within(drawer).getByRole('button', { name: 'Save & Revalidate' })).toBeDisabled()
    server.resetHandlers(); await client.refetchQueries({ queryKey: ['document-status', status.document_id] })
    await waitFor(() => expect(within(drawer).queryByText(/saving is paused/)).not.toBeInTheDocument())
    await user.click(within(drawer).getByRole('button', { name: 'Save & Revalidate' }))
    expect(await within(drawer).findByText('Correction saved and validation refreshed.')).toBeInTheDocument()
    expect(within(drawer).getByText(/Original: 110.00/)).toBeInTheDocument()
    expect(within(drawer).getAllByText(/Revision 2/)).toHaveLength(2)
    expect(screen.getByLabelText('Document summary')).toHaveTextContent('Approved—')
    await user.click(within(drawer).getByRole('button', { name: 'Cancel' }))
    await user.click(screen.getByRole('link', { name: 'Search Documents' }))
    await user.type(screen.getByLabelText('Keyword search'), 'Corrected Supplier{Enter}')
    expect(await screen.findByText('1 matching document')).toBeInTheDocument()
    expect(screen.getByText('invoice.pdf')).toBeInTheDocument()
  })
  it('preserves edits after revision conflict and rebases only edited fields', async () => {
    const original = fixture('doc', 'batch'); const newer = fixture('doc', 'batch'); newer.revision = 2; newer.extraction!.invoices[0].supplier_name = 'New supplier'
    server.use(http.patch(`${API_BASE_URL}/documents/doc/corrections`, () => HttpResponse.json({ error: { code: 'REVISION_CONFLICT', message: 'Changed' } }, { status: 409 })), http.get(`${API_BASE_URL}/documents/doc/results`, () => HttpResponse.json(newer)))
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } }); const user = userEvent.setup()
    render(<QueryClientProvider client={client}><ReviewDrawer result={original} invoiceIndex={0} close={() => {}} /></QueryClientProvider>)
    await user.clear(screen.getByLabelText('Total')); await user.type(screen.getByLabelText('Total'), '111.00'); await user.type(screen.getByLabelText('Correction reason'), 'Checked')
    await user.click(screen.getByRole('button', { name: 'Save & Revalidate' }))
    expect(await screen.findByText(/result revision changed/i)).toBeInTheDocument()
    expect(screen.getByLabelText('Total')).toHaveValue('111.00')
    expect(screen.getByRole('button', { name: 'Save & Revalidate' })).toBeDisabled()
    await user.click(await screen.findByRole('button', { name: 'Review latest values and keep edits' }))
    expect(screen.getByLabelText('Supplier name')).toHaveValue('New supplier')
    expect(screen.getByLabelText('Total')).toHaveValue('111.00')
  })
  it('reprocesses a failed document without adding another document', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
    render(<QueryClientProvider client={client}><MemoryRouter><App /></MemoryRouter></QueryClientProvider>)
    const user = userEvent.setup(); await user.click(screen.getByRole('button', { name: 'Upload Documents' }))
    const dialog = screen.getByRole('dialog'); fireEvent.change(within(dialog).getByLabelText('Select documents'), { target: { files: [new NodeFile(['x'], 'failed.pdf')] } })
    await user.click(within(dialog).getByRole('button', { name: 'Upload & Process (1)' }))
    const query = await waitFor(() => { const found = client.getQueryCache().findAll({ queryKey: ['document-status'] }); expect(found).toHaveLength(1); return found[0] })
    await waitFor(() => expect(query.state.data).toBeDefined()); const status = query.state.data as { document_id: string }
    client.setQueryData(['document-results', status.document_id], fixture(status.document_id, 'batch'))
    setMockDocumentStatus(status.document_id, { status: 'failed', attempt: 1 })
    await client.refetchQueries({ queryKey: ['document-status', status.document_id] })
    await user.click(await screen.findByRole('button', { name: 'Reprocess' }))
    await waitFor(() => expect(screen.getByText(/queued · attempt 2/)).toBeInTheDocument())
    expect(client.getQueryData(['document-results', status.document_id])).toBeUndefined()
    expect(client.getQueryCache().findAll({ queryKey: ['document-status'] })).toHaveLength(1)
    expect(screen.getByLabelText('Document summary')).toHaveTextContent('Total documents1')
    vi.restoreAllMocks()
  })
})
