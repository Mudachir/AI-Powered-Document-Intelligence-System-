import { useEffect, useState, type FormEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Search } from 'lucide-react'
import { searchDocuments } from '@/api/documents'
import { DocumentDetailsDrawer } from '@/features/documents/DocumentDetailsDrawer'
import { TablePreview } from '@/features/documents/TablePreview'
import { formatSize } from '@/features/documents/upload'
import { queryKeys } from '@/lib/queryClient'
import type { DocumentSearchParams, DocumentSummary, ProcessingStatus, ValidationStatus } from '@/types/api'

export function SearchDocumentsPage() {
  const [input, setInput] = useState(''); const [keyword, setKeyword] = useState('')
  const [mode, setMode] = useState<'keyword' | 'semantic'>('keyword')
  const [fileType, setFileType] = useState(''); const [status, setStatus] = useState(''); const [validation, setValidation] = useState('')
  const [page, setPage] = useState(1); const [pageSize, setPageSize] = useState(20); const [selected, setSelected] = useState<DocumentSummary | null>(null)
  const filters: DocumentSearchParams = { q: keyword || undefined, mode, deduplicate: 'true', file_type: fileType || undefined, status: (status || undefined) as ProcessingStatus | undefined, validation_status: (validation || undefined) as ValidationStatus | undefined, limit: pageSize, offset: (page - 1) * pageSize }
  const search = useQuery({ queryKey: queryKeys.documents(filters), queryFn: ({ signal }) => searchDocuments(filters, signal), enabled: mode !== 'semantic' || !!keyword })
  const total = search.data?.total; const pages = total === undefined ? 0 : Math.ceil(total / pageSize)
  useEffect(() => { if (total !== undefined && page > Math.max(1, pages)) { const id = setTimeout(() => setPage(Math.max(1, pages)), 0); return () => clearTimeout(id) } }, [total, page, pages])
  const submit = (event: FormEvent) => { event.preventDefault(); setKeyword(input.trim()); setPage(1) }
  const clear = () => { setInput(''); setKeyword(''); setMode('keyword'); setFileType(''); setStatus(''); setValidation(''); setPage(1) }
  const narrowed = !!(keyword || fileType || status || validation)
  return <><div className="page-heading search-heading"><h1>Search Documents</h1><p>Find and inspect previously processed documents.</p></div>
    <section className="search-panel" aria-label="Search documents"><form onSubmit={submit} className="search-form"><label>Search mode<select value={mode} onChange={event => { setMode(event.target.value as 'keyword' | 'semantic'); setPage(1) }}><option value="keyword">Keyword</option><option value="semantic">Semantic</option></select></label><label className="search-keyword">{mode === 'keyword' ? 'Keyword search' : 'Semantic search'}<input value={input} onChange={event => setInput(event.target.value)} placeholder="Search by document name, invoice number or supplier..." /></label><button className="button primary" type="submit"><Search size={16} /> Search</button><button className="button secondary" type="button" onClick={clear}>Clear</button></form>
      <div className="search-filters"><label>File type<select value={fileType} onChange={event => { setFileType(event.target.value); setPage(1) }}><option value="">All file types</option>{['pdf', 'jpeg', 'png', 'tiff', 'xlsx', 'xls', 'csv'].map(type => <option key={type} value={type}>{type.toUpperCase()}</option>)}</select></label>
        <label>Processing status<select value={status} onChange={event => { setStatus(event.target.value); setPage(1) }}><option value="">All statuses</option><option value="queued">Queued</option><option value="processing">Processing</option><option value="completed">Completed</option><option value="partial_success">Partially completed</option><option value="failed">Failed</option></select></label>
        <label>Validation status<select value={validation} onChange={event => { setValidation(event.target.value); setPage(1) }}><option value="">All validation statuses</option><option value="valid">Valid</option><option value="requires_review">Requires review</option><option value="not_validated">Not validated</option></select></label></div>
    </section>
    <section className="search-results" aria-label="Search results"><header><h2>Documents</h2><div className="search-header-actions"><span>{mode === 'semantic' && !keyword ? 'Enter a query' : search.isError ? 'Count unavailable' : total === undefined ? 'Loading…' : `${total} matching document${total === 1 ? '' : 's'}`}</span><TablePreview documents={search.data?.documents ?? []} disabled={search.isFetching || search.isError || !search.data?.documents.length} /></div></header>
      {mode === 'semantic' && !keyword && <p>Enter a query to search by meaning.</p>}{search.isLoading && <p role="status">Loading documents…</p>}{search.isFetching && !search.isLoading && <p role="status">Refreshing documents…</p>}
      {search.isError && <p role="alert">Documents could not be loaded. <button className="text-button" onClick={() => void search.refetch()}>Retry</button></p>}
      {!search.isError && search.data && search.data.documents.length === 0 && <p>{total === 0 ? narrowed ? 'No documents match your search.' : 'No documents are currently available.' : 'This page is no longer available. Loading the last page…'}</p>}
      {!search.isError && !!search.data?.documents.length && <div className="results-scroll"><table><thead><tr>{['Document', 'File type', 'File size', 'Invoices', 'Processing', 'Validation', 'Issues', 'Uploaded', 'Action'].map(name => <th key={name}>{name}</th>)}</tr></thead><tbody>{search.data.documents.map(doc => <tr key={doc.document_id}><td>{doc.filename}</td><td>{doc.file_type?.toUpperCase() ?? '—'}</td><td>{Number.isFinite(doc.file_size) ? formatSize(doc.file_size) : '—'}</td><td>{doc.invoice_count ?? '—'}</td><td>{doc.status.replaceAll('_', ' ')}</td><td>{doc.validation_status?.replaceAll('_', ' ') ?? 'Unavailable'}</td><td>{doc.validation_issue_count ?? '—'}</td><td>{Number.isNaN(Date.parse(doc.created_at)) ? 'Unavailable' : new Date(doc.created_at).toLocaleDateString()}</td><td><button className="text-button" onClick={() => setSelected(doc)}>View</button></td></tr>)}</tbody></table></div>}
      {!search.isError && total !== undefined && page <= Math.max(1, pages) && <footer className="pagination"><span>{total === 0 ? 'Showing 0 of 0 documents' : `Showing ${(page - 1) * pageSize + 1}–${Math.min(page * pageSize, total)} of ${total} documents`}</span><label>Page size<select value={pageSize} onChange={event => { setPageSize(Number(event.target.value)); setPage(1) }}>{[10, 20, 50, 100].map(size => <option key={size} value={size}>{size}</option>)}</select></label><span>Page {page} of {Math.max(1, pages)}</span><button className="button secondary" disabled={page <= 1 || search.isFetching} onClick={() => setPage(current => current - 1)}>Previous</button><button className="button secondary" disabled={page >= pages || search.isFetching} onClick={() => setPage(current => current + 1)}>Next</button></footer>}
    </section>{selected && <DocumentDetailsDrawer key={selected.document_id} document={selected} close={() => setSelected(null)} />}
  </>
}
