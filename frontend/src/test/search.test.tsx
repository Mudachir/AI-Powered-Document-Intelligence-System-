import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { File as NodeFile } from 'node:buffer'
import { http, HttpResponse } from 'msw'
import App from '@/App'
import { API_BASE_URL } from '@/api/client'
import { correctDocument, getDocumentResults, searchDocuments, uploadDocuments } from '@/api/documents'
import { previewCsv } from '@/features/documents/previewCsv'
import { setMockDocumentResults, setMockDocumentStatus } from '@/mocks/handlers'
import { server } from '@/mocks/server'
import type { DocumentResultsResponse, ExtractedInvoice } from '@/types/api'

const invoice: ExtractedInvoice = { invoice_number: '000123', invoice_date: null, supplier_name: 'Acme Supplier', customer_name: 'Customer Co', subtotal: '100.000000000000001', tax: null, total: '100.000000000000001', currency: 'EUR', sources: [], issues: [], line_items: [{ description: 'Widget', quantity: '1.00', unit_price: '100.000000000000001', amount: '100.000000000000001', sources: [], issues: [] }] }
async function seed() {
  const batch = await uploadDocuments([new NodeFile(['a'], 'alpha.PDF') as File, new NodeFile(['b'], 'beta.jpg') as File])
  const doc = batch.documents[0]; const extraction = { schema_version: '1.0' as const, document_id: doc.document_id, filename: doc.filename, file_type: 'pdf', status: 'success' as const, invoices: [structuredClone(invoice), { ...structuredClone(invoice), invoice_number: 'SECOND' }], metrics: { processing_time_seconds: null, api_requests: 0, successful_requests: 0, failed_requests: 0, input_tokens: null, output_tokens: null, total_tokens: null }, warnings: ['Review image'], errors: [] }
  const result: DocumentResultsResponse = { document_id: doc.document_id, batch_id: batch.batch_id, filename: doc.filename, status: 'completed', validation_status: 'valid', revision: 1, original_extraction: structuredClone(extraction), extraction, validation: null, corrections: [] }
  setMockDocumentResults(doc.document_id, result); setMockDocumentStatus(doc.document_id, { status: 'completed', validation_status: 'valid', attempt: 1 })
  return batch
}
function mount() { const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } }); return render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/documents']}><App /></MemoryRouter></QueryClientProvider>) }

describe('document search', () => {
  it('previews current page invoices and handles documents without results or line items', async () => {
    const batch = await seed()
    const result = await getDocumentResults(batch.documents[0].document_id)
    result.extraction!.invoices[1].line_items = []
    setMockDocumentResults(batch.documents[0].document_id, result)
    const requested: string[] = []
    const onRequest = ({ request }: { request: Request }) => { if (request.url.endsWith('/results')) requested.push(request.url) }
    server.events.on('request:start', onRequest)
    const user = userEvent.setup(); mount()
    await screen.findByText('2 matching documents')
    const trigger = screen.getByRole('button', { name: 'Table Preview' })
    await user.click(trigger)
    const dialog = screen.getByRole('dialog', { name: 'Invoice Data Preview' })
    expect(await within(dialog).findByText('SECOND')).toBeInTheDocument()
    expect(within(dialog).getByText(/Results unavailable for 1 document/)).toBeInTheDocument()
    expect(within(dialog).getByText(/beta.jpg/)).toBeInTheDocument()
    expect(within(dialog).getAllByText('100.000000000000001').length).toBeGreaterThan(0)
    expect(within(dialog).getByText('SECOND').closest('tr')).toHaveTextContent('—')
    expect(requested.some(url => url.includes(batch.documents[1].document_id))).toBe(false)
    server.events.removeListener('request:start', onRequest)
    await user.click(within(dialog).getByRole('button', { name: 'Close table preview' }))
    expect(trigger).toHaveFocus()
  })
  it('escapes CSV quotes, line breaks, commas and spreadsheet formulas', () => {
    const csv = previewCsv([{ key: 'one', values: ['invoice, "one"\n.pdf', '=HYPERLINK("bad")', '-10.00', '', 'line\nbreak'] }])
    expect(csv).toContain('"invoice, ""one""\n.pdf"')
    expect(csv).toContain('"\'=HYPERLINK(""bad"")"')
    expect(csv).toContain('"-10.00"')
    expect(csv).toContain('"line\nbreak"')
  })
  it('reports a failed result request without hiding the preview', async () => {
    await seed()
    server.use(http.get(`${API_BASE_URL}/documents/:id/results`, () => HttpResponse.json({ error: { code: 'HTTP_409', message: 'Unavailable' } }, { status: 409 })))
    const user = userEvent.setup(); mount()
    await screen.findByText('2 matching documents')
    await user.click(screen.getByRole('button', { name: 'Table Preview' }))
    const dialog = screen.getByRole('dialog', { name: 'Invoice Data Preview' })
    expect(await within(dialog).findByText(/Results unavailable for 2 documents/, {}, { timeout: 4000 })).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Retry unavailable results' })).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Download CSV' })).toBeDisabled()
  })
  it('submits semantic queries through the existing search endpoint', async () => {
    const requests: string[] = []
    server.use(http.get(`${API_BASE_URL}/documents/search`, ({ request }) => {
      const params = new URL(request.url).searchParams
      requests.push(`${params.get('mode')}:${params.get('q')}:${params.get('deduplicate')}`)
      return HttpResponse.json({ total: 0, limit: 20, offset: 0, documents: [] })
    }))
    const user = userEvent.setup(); mount()
    await screen.findByText('No documents are currently available.')
    await user.selectOptions(screen.getByLabelText('Search mode'), 'semantic')
    expect(screen.getByText('Enter a query to search by meaning.')).toBeInTheDocument()
    await user.type(screen.getByLabelText('Semantic search'), 'unpaid invoices{Enter}')
    await waitFor(() => expect(requests).toContain('keyword:null:true'))
    await waitFor(() => expect(requests).toContain('semantic:unpaid invoices:true'))
  })
  it('lists documents and searches invoice and supplier content with filters', async () => {
    await seed(); const user = userEvent.setup(); mount()
    expect(await screen.findByText('2 matching documents')).toBeInTheDocument()
    await user.type(screen.getByLabelText('Keyword search'), '  000123  '); await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('1 matching document')).toBeInTheDocument(); expect(screen.getByText('alpha.PDF')).toBeInTheDocument(); expect(screen.queryByText('beta.jpg')).not.toBeInTheDocument()
    await user.clear(screen.getByLabelText('Keyword search')); await user.type(screen.getByLabelText('Keyword search'), 'acme supplier{Enter}')
    expect(await screen.findByText('alpha.PDF')).toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('File type'), 'jpeg'); expect(await screen.findByText('No documents match your search.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Clear' })); expect(await screen.findByText('2 matching documents')).toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('File type'), 'jpeg'); await user.selectOptions(screen.getByLabelText('Processing status'), 'queued')
    expect(await screen.findByText('beta.jpg')).toBeInTheDocument(); expect(screen.queryByText('alpha.PDF')).not.toBeInTheDocument()
  })
  it('opens read-only results with multiple invoices and exact decimal strings', async () => {
    await seed(); const user = userEvent.setup(); mount(); await screen.findByText('alpha.PDF')
    const row = screen.getByText('alpha.PDF').closest('tr')!; await user.click(within(row).getByRole('button', { name: 'View' }))
    const dialog = await screen.findByRole('dialog', { name: 'Document details' }); expect(await within(dialog).findByText('000123')).toBeInTheDocument()
    expect(within(dialog).getAllByText('100.000000000000001').length).toBeGreaterThan(0)
    expect(within(dialog).queryByRole('button', { name: /save/i })).not.toBeInTheDocument()
    await user.selectOptions(within(dialog).getByLabelText('Invoice'), '1'); expect(within(dialog).getByText('SECOND')).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Close' })); expect(within(row).getByRole('button', { name: 'View' })).toHaveFocus()
  })
  it('shows queued metadata without requesting results', async () => {
    await seed(); const user = userEvent.setup(); let requests = 0
    server.use(http.get(`${API_BASE_URL}/documents/:id/results`, () => { requests++; return HttpResponse.error() }))
    mount(); const row = (await screen.findByText('beta.jpg')).closest('tr')!; await user.click(within(row).getByRole('button', { name: 'View' }))
    expect(screen.getByText('Extracted information is not yet available.')).toBeInTheDocument(); expect(requests).toBe(0)
  })
  it('filters validation status and handles an unavailable result independently', async () => {
    const batch = await seed(); const user = userEvent.setup()
    server.use(http.get(`${API_BASE_URL}/documents/:id/results`, ({ params }) => params.id === batch.documents[0].document_id ? HttpResponse.json({ error: { code: 'RESULTS_UNAVAILABLE', message: 'Unavailable' } }, { status: 409 }) : HttpResponse.error()))
    mount(); await user.selectOptions(screen.getByLabelText('Validation status'), 'valid')
    const row = (await screen.findByText('alpha.PDF')).closest('tr')!; expect(screen.queryByText('beta.jpg')).not.toBeInTheDocument()
    await user.click(within(row).getByRole('button', { name: 'View' }))
    expect(await screen.findByText(/Document results are unavailable/, {}, { timeout: 4000 })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })
  it('reports search failures without fabricating counts', async () => {
    server.use(http.get(`${API_BASE_URL}/documents/search`, () => HttpResponse.error())); mount()
    expect(await screen.findByText(/Documents could not be loaded/)).toBeInTheDocument(); expect(screen.getByText('Count unavailable')).toBeInTheDocument()
  })
  it('uses server offsets and totals rather than locally paginating', async () => {
    const offsets: string[] = []
    server.use(http.get(`${API_BASE_URL}/documents/search`, ({ request }) => { const q = new URL(request.url).searchParams; offsets.push(q.get('offset') ?? ''); const offset = Number(q.get('offset')); const limit = Number(q.get('limit')); return HttpResponse.json({ total: 45, limit, offset, documents: [{ document_id: `id-${offset}`, batch_id: 'batch', filename: `page-${offset}.pdf`, file_type: 'pdf', file_size: 10, status: 'completed', validation_status: null, invoice_count: 0, validation_issue_count: 0, attempt: 1, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z' }] }) }))
    const user = userEvent.setup(); mount(); expect(await screen.findByText('page-0.pdf')).toBeInTheDocument(); await user.click(screen.getByRole('button', { name: 'Next' })); expect(await screen.findByText('page-20.pdf')).toBeInTheDocument(); expect(offsets).toContain('20')
    await user.selectOptions(screen.getByLabelText('Page size'), '10'); expect(await screen.findByText('page-0.pdf')).toBeInTheDocument(); expect(screen.getByText('Page 1 of 5')).toBeInTheDocument()
  })
  it('searches current corrected values rather than stale extraction values', async () => {
    const batch = await seed(); const id = batch.documents[0].document_id
    await correctDocument(id, { revision: 1, invoice_index: 0, fields: { invoice_number: 'NEW-456' }, reason: 'Checked' })
    expect((await searchDocuments({ q: 'NEW-456' })).total).toBe(1)
    expect((await searchDocuments({ q: '000123' })).total).toBe(0)
    expect((await searchDocuments({ q: 'CUSTOMER CO' })).total).toBe(1)
  })
  it('discards delayed responses for old search keys', async () => {
    let release!: () => void; const gate = new Promise<void>(resolve => { release = resolve })
    server.use(http.get(`${API_BASE_URL}/documents/search`, async ({ request }) => { const q = new URL(request.url).searchParams.get('q'); if (q === 'old') await gate; return HttpResponse.json({ total: 0, limit: 20, offset: 0, documents: [] }) }))
    const user = userEvent.setup(); mount(); const input = screen.getByLabelText('Keyword search'); await user.type(input, 'old{Enter}'); await user.clear(input); await user.type(input, 'new{Enter}'); expect(await screen.findByText('No documents match your search.')).toBeInTheDocument(); release(); await waitFor(() => expect(input).toHaveValue('new'))
  })
})
