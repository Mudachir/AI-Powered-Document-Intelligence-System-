import { useState } from 'react'
import { useQueries } from '@tanstack/react-query'
import { getDocumentResults } from '@/api/documents'
import type { DocumentResultsResponse, UploadResponse } from '@/types/api'
import { useBatches } from './batchContext'
import { aggregateBatch } from './processingAggregation'
import { ReviewDrawer } from './ReviewDrawer'

export function ExtractedData({ batch }: { batch: UploadResponse }) {
  const { monitored } = useBatches(); const docs = batch.documents.map(doc => monitored[doc.document_id] ?? { initial: doc, unavailable: false })
  const terminal = aggregateBatch(docs).terminal
  const eligible = docs.filter(doc => doc.status?.status === 'completed' || doc.status?.status === 'partial_success')
  const queries = useQueries({ queries: eligible.map(doc => ({ queryKey: ['document-results', doc.initial.document_id], queryFn: ({ signal }: { signal: AbortSignal }) => getDocumentResults(doc.initial.document_id, signal), enabled: terminal, retry: 1 })) })
  const [selected, setSelected] = useState<{ id: string; index: number; snapshot: DocumentResultsResponse } | null>(null)
  const results = queries.flatMap(query => query.data ? [query.data] : [])
  const rows = results.flatMap(result => (result.extraction?.invoices ?? []).map((invoice, index) => ({ result, invoice, index })))
  const current = results.find(result => result.document_id === selected?.id) ?? selected?.snapshot
  const selectedQuery = selected ? queries[eligible.findIndex(doc => doc.initial.document_id === selected.id)] : undefined
  const unavailable = !terminal || !selectedQuery?.data || selectedQuery.isError || selectedQuery.isFetching
  return <><section hidden={!terminal} className="extracted-data" aria-label={`Extracted data for batch ${batch.batch_id}`}><header><div><h2>Extracted data</h2><p>Review and correct extracted invoice information.</p></div><span>{batch.total_documents} documents · {rows.length} invoices</span></header>
    {queries.some(query => query.isLoading) && <p>Loading results…</p>}
    {queries.map((query, i) => query.isError && <p role="alert" key={eligible[i].initial.document_id}>Results unavailable for {eligible[i].initial.filename}. <button className="text-button" onClick={() => void query.refetch()}>Retry</button></p>)}
    {!queries.some(query => query.isLoading) && !rows.length && <p>No usable invoices available.</p>}
    {rows.length > 0 && <div className="results-scroll"><table><thead><tr>{['Document', 'Invoice number', 'Invoice date', 'Supplier', 'Customer', 'Subtotal', 'Tax', 'Total', 'Currency', 'Validation', 'Action'].map(title => <th key={title}>{title}</th>)}</tr></thead><tbody>{rows.map(({ result, invoice, index }) => <tr key={`${result.document_id}:${index}`}><td>{result.filename}{result.status === 'partial_success' && ' (partial)'}</td><td>{invoice.invoice_number ?? '—'}</td><td>{invoice.invoice_date ?? '—'}</td><td>{invoice.supplier_name ?? '—'}</td><td>{invoice.customer_name ?? '—'}</td><td>{invoice.subtotal ?? '—'}</td><td>{invoice.tax ?? '—'}</td><td>{invoice.total ?? '—'}</td><td>{invoice.currency ?? '—'}</td><td>{result.validation?.invoices.find(item => item.invoice_index === index)?.status?.replace('_', ' ') ?? 'Not validated'}</td><td><button className="text-button" onClick={() => setSelected({ id: result.document_id, index, snapshot: result })}>Edit</button></td></tr>)}</tbody></table></div>}
  </section>{current && selected && <ReviewDrawer key={`${selected.id}:${selected.index}`} result={current} invoiceIndex={selected.index} close={() => setSelected(null)} unavailableReason={unavailable ? 'Processing status or current results are unavailable. Your edits are preserved; saving is paused until results are current.' : undefined} />}</>
}
