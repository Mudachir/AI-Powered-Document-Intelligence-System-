import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { http, HttpResponse } from 'msw'
import App from '@/App'
import { API_BASE_URL } from '@/api/client'
import { searchDocuments, uploadDocuments } from '@/api/documents'
import { server } from '@/mocks/server'
import { EXTENSIONS, fileError, MAX_FILE_SIZE, MAX_TOTAL_SIZE, selectionErrors } from '@/features/documents/upload'
import { File as NodeFile } from 'node:buffer'

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(<QueryClientProvider client={client}><MemoryRouter><App /></MemoryRouter></QueryClientProvider>)
}
const file = (name: string, content = 'sample') => new NodeFile([content], name) as File

describe('file validation', () => {
  it('accepts all supported extensions and uppercase; rejects unsupported and empty', () => {
    for (const ext of EXTENSIONS) expect(fileError(file(`a.${ext.toUpperCase()}`))).toBeNull()
    expect(fileError(file('a.html'))).toMatch(/not supported/)
    expect(fileError(file('a.pdf', ''))).toMatch(/Empty/)
  })
  it('enforces exact individual, count and total limits using metadata', () => {
    expect(fileError({ name: 'a.pdf', size: MAX_FILE_SIZE })).toBeNull()
    expect(fileError({ name: 'a.pdf', size: MAX_FILE_SIZE + 1 })).toMatch(/100 MiB/)
    const entry = (size: number, id: string) => ({ id, file: { name: 'a.pdf', size } as File })
    expect(selectionErrors(Array.from({ length: 11 }, (_, i) => entry(1, `${i}`)))).toHaveLength(1)
    expect(selectionErrors([entry(MAX_TOTAL_SIZE, 'a')])).toHaveLength(0)
    expect(selectionErrors([entry(MAX_TOTAL_SIZE + 1, 'a')])).toHaveLength(1)
  })
})

describe('overview and upload', () => {
  it('shows empty metrics and unavailable approval', async () => {
    mount()
    expect(await screen.findByRole('heading', { name: 'No documents yet' })).toBeInTheDocument()
    expect(screen.getByText('Available when approval is supported')).toBeInTheDocument()
    expect(screen.getByLabelText('Document summary')).toHaveTextContent('Total documents0')
  })
  it('validates, removes, uploads and keeps multiple accepted batches through navigation', async () => {
    const user = userEvent.setup(); mount()
    await user.click(screen.getByRole('button', { name: 'Upload Documents' }))
    let dialog = screen.getByRole('dialog', { name: 'Upload documents' })
    const input = within(dialog).getByLabelText('Select documents')
    fireEvent.change(input, { target: { files: [file('first.pdf'), file('bad.exe')] } })
    expect(within(dialog).getByText('This file format is not supported.')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Upload & Process (2)' })).toBeDisabled()
    await user.click(within(dialog).getByRole('button', { name: 'Remove bad.exe' }))
    await user.click(within(dialog).getByRole('button', { name: 'Upload & Process (1)' }))
    expect(await screen.findByText('first.pdf')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByLabelText('Document summary')).toHaveTextContent('Total documents1'))
    await user.click(screen.getByRole('button', { name: 'Upload Documents' }))
    dialog = screen.getByRole('dialog', { name: 'Upload documents' })
    fireEvent.drop(dialog.querySelector('.dropzone')!, { dataTransfer: { files: [file('second.csv')] } })
    await user.click(within(dialog).getByRole('button', { name: 'Upload & Process (1)' }))
    expect(await screen.findByText('second.csv')).toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'Search Documents' }))
    await user.click(screen.getByRole('link', { name: 'Overview' }))
    expect(screen.getByText('first.pdf')).toBeInTheDocument()
    expect(screen.getByText('second.csv')).toBeInTheDocument()
  })
  it('retains files and does not retry when the queue is full', async () => {
    let attempts = 0
    server.use(http.post(`${API_BASE_URL}/documents/upload`, () => { attempts++; return HttpResponse.json({ error: { code: 'QUEUE_FULL', message: 'Unavailable' } }, { status: 503 }) }))
    const user = userEvent.setup(); mount(); await user.click(screen.getByRole('button', { name: 'Upload Documents' }))
    const dialog = screen.getByRole('dialog'); fireEvent.change(within(dialog).getByLabelText('Select documents'), { target: { files: [file('retry.pdf')] } })
    await user.click(within(dialog).getByRole('button', { name: 'Upload & Process (1)' }))
    expect(await within(dialog).findByText(/queue is full or unavailable/)).toBeInTheDocument()
    expect(within(dialog).getByText('retry.pdf')).toBeInTheDocument(); expect(attempts).toBe(1)
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await user.click(screen.getByRole('button', { name: 'Upload Documents' }))
    expect(screen.queryByText('retry.pdf')).not.toBeInTheDocument()
  })
  it.each([[413, 'Upload limit exceeded'], [415, 'file format is unsupported']])('shows a safe error for HTTP %s', async (status, expected) => {
    server.use(http.post(`${API_BASE_URL}/documents/upload`, () => HttpResponse.json({ error: { code: 'INVALID', message: 'sensitive detail' } }, { status })))
    const user = userEvent.setup(); mount(); await user.click(screen.getByRole('button', { name: 'Upload Documents' }))
    const dialog = screen.getByRole('dialog'); fireEvent.change(within(dialog).getByLabelText('Select documents'), { target: { files: [file('invoice.pdf')] } })
    await user.click(within(dialog).getByRole('button', { name: 'Upload & Process (1)' }))
    expect(await within(dialog).findByText(new RegExp(expected, 'i'))).toBeInTheDocument()
    expect(within(dialog).getByText('invoice.pdf')).toBeInTheDocument()
    expect(within(dialog).queryByText('sensitive detail')).not.toBeInTheDocument()
  })
  it('uses server totals and subtracts overlapping attention filters', async () => {
    server.use(http.get(`${API_BASE_URL}/documents/search`, ({ request }) => {
      const q = new URL(request.url).searchParams; const status = q.get('status'); const review = q.get('validation_status')
      const total = review ? (status === 'failed' ? 2 : status === 'partial_success' ? 1 : 7) : status === 'queued' ? 2 : status === 'processing' ? 3 : status === 'completed' ? 11 : status === 'failed' ? 3 : status === 'partial_success' ? 4 : 25
      return HttpResponse.json({ total, limit: 1, offset: 0, documents: [] })
    }))
    mount(); await waitFor(() => expect(screen.getByLabelText('Document summary')).toHaveTextContent('Total documents25'))
    const panel = screen.getByLabelText('Document summary')
    expect(panel).toHaveTextContent('Processing5'); expect(panel).toHaveTextContent('Completed11'); expect(panel).toHaveTextContent('Requires attention11')
  })
  it('shows unavailable counts on a search failure', async () => {
    server.use(http.get(`${API_BASE_URL}/documents/search`, () => HttpResponse.error()))
    mount(); expect(await screen.findByText(/counts are unavailable/)).toBeInTheDocument()
    expect(screen.getByLabelText('Document summary')).toHaveTextContent('Total documents—')
  })
  it('prevents closing or resubmitting while pending, then restores focus on Escape', async () => {
    let finish!: () => void; let requests = 0
    const pending = new Promise<void>(resolve => { finish = resolve })
    server.use(http.post(`${API_BASE_URL}/documents/upload`, async () => { requests++; await pending; return HttpResponse.json({ error: { code: 'QUEUE_FULL', message: 'Unavailable' } }, { status: 503 }) }))
    const user = userEvent.setup(); mount(); const trigger = screen.getByRole('button', { name: 'Upload Documents' }); await user.click(trigger)
    const dialog = screen.getByRole('dialog'); fireEvent.change(within(dialog).getByLabelText('Select documents'), { target: { files: [file('wait.pdf')] } })
    await user.click(within(dialog).getByRole('button', { name: 'Upload & Process (1)' }))
    expect(await within(dialog).findByRole('button', { name: 'Uploading documents…' })).toBeDisabled()
    await user.keyboard('{Escape}'); expect(screen.getByRole('dialog')).toBeInTheDocument(); expect(requests).toBe(1)
    finish(); await within(dialog).findByText(/queue is full/); await user.keyboard('{Escape}')
    await waitFor(() => expect(trigger).toHaveFocus())
  })
})

describe('mock upload and search', () => {
  it('registers duplicate filenames separately and filters before pagination', async () => {
    const response = await uploadDocuments([file('same.pdf'), file('same.pdf')])
    expect(new Set(response.documents.map(doc => doc.document_id)).size).toBe(2)
    const result = await searchDocuments({ status: 'queued', batch_id: response.batch_id, limit: 1, offset: 1 })
    expect(result.total).toBe(2); expect(result.documents).toHaveLength(1)
  })
  it('returns a backend-shaped error for invalid multipart requests', async () => {
    const response = await fetch(`${API_BASE_URL}/documents/upload`, { method: 'POST', body: new FormData() })
    expect(response.status).toBe(422); expect(await response.json()).toHaveProperty('error.code')
  })
})
