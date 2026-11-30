import * as Dialog from '@radix-ui/react-dialog'
import { useQuery } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { getDocumentResults, getDocumentStatus } from '@/api/documents'
import { queryKeys } from '@/lib/queryClient'
import type { DocumentSummary, SourceReference } from '@/types/api'

const fields = ['invoice_number', 'invoice_date', 'supplier_name', 'customer_name', 'subtotal', 'tax', 'total', 'currency'] as const
const label = (value: string) => value.replaceAll('_', ' ')
function Sources({ sources }: { sources: SourceReference[] }) {
  return sources.length ? <ul>{sources.map((source, i) => <li key={i}>{source.page_numbers.length > 0 && `Pages ${source.page_numbers.join(', ')}`} {source.sheet_name && `Sheet ${source.sheet_name}`} {source.row_start !== null && `Rows ${source.row_start}${source.row_end !== null ? `–${source.row_end}` : ''}`}</li>)}</ul> : null
}
export function DocumentDetailsDrawer({ document: doc, close }: { document: DocumentSummary; close: () => void }) {
  const trigger = useRef(document.activeElement instanceof HTMLElement ? document.activeElement : null); const [index, setIndex] = useState(0)
  const eligible = doc.status === 'completed' || doc.status === 'partial_success'
  const result = useQuery({ queryKey: queryKeys.documentResults(doc.document_id), queryFn: ({ signal }) => getDocumentResults(doc.document_id, signal), enabled: eligible, retry: 1 })
  const status = useQuery({ queryKey: queryKeys.documentStatus(doc.document_id), queryFn: ({ signal }) => getDocumentStatus(doc.document_id, signal), enabled: doc.status === 'failed', retry: 1 })
  const extraction = result.data?.extraction; const invoice = extraction?.invoices[index]; const original = result.data?.original_extraction?.invoices[index]
  const invoiceValidation = result.data?.validation?.invoices.find(item => item.invoice_index === index)
  const issues = [...(result.data?.validation?.issues ?? []), ...(invoiceValidation?.issues ?? [])].filter((issue, position, all) => all.findIndex(other => JSON.stringify(other) === JSON.stringify(issue)) === position)
  return <Dialog.Root open onOpenChange={open => { if (!open) close() }}><Dialog.Portal><Dialog.Overlay className="dialog-overlay" /><Dialog.Content className="review-drawer" onCloseAutoFocus={event => { event.preventDefault(); trigger.current?.focus() }}>
    <header className="review-header"><div><Dialog.Title>Document details</Dialog.Title><Dialog.Description>{doc.filename}</Dialog.Description></div><Dialog.Close asChild><button className="icon-button" aria-label="Close document details">×</button></Dialog.Close></header>
    <div className="review-body"><h3>Document information</h3><dl className="detail-grid"><dt>File type</dt><dd>{doc.file_type?.toUpperCase() ?? 'Unavailable'}</dd><dt>Processing status</dt><dd>{label(doc.status)}</dd><dt>Validation status</dt><dd>{doc.validation_status ? label(doc.validation_status) : 'Unavailable'}</dd><dt>Attempt</dt><dd>{doc.attempt}</dd><dt>Revision</dt><dd>{result.data?.revision ?? 'Unavailable'}</dd></dl>
      {(doc.status === 'queued' || doc.status === 'processing') && <p>Extracted information is not yet available.</p>}
      {doc.status === 'failed' && <><p>Usable extracted results are unavailable.</p>{status.isLoading && <p>Loading processing status…</p>}{status.data?.error && <p>Processing error: {/^[A-Z][A-Z0-9_]{0,63}$/.test(status.data.error.code) ? status.data.error.code : 'PROCESSING_ERROR'}</p>}{status.isError && <p>Processing details are unavailable. <button className="text-button" onClick={() => void status.refetch()}>Retry</button></p>}</>}
      {doc.status === 'partial_success' && <p>Processing was partially successful; extraction or validation may be incomplete.</p>}
      {eligible && result.isLoading && <p>Loading document results…</p>}
      {eligible && result.isError && <p role="alert">Document results are unavailable. <button className="text-button" onClick={() => void result.refetch()}>Retry</button></p>}
      {result.data && <>
        {(extraction?.invoices.length ?? 0) > 1 && <label>Invoice<select value={index} onChange={event => setIndex(Number(event.target.value))}>{extraction!.invoices.map((_, i) => <option value={i} key={i}>Invoice {i + 1}</option>)}</select></label>}
        {!invoice && <p>No extracted invoices are available.</p>}
        {invoice && <><h3>Invoice information</h3><dl className="detail-grid">{fields.map(field => <div className="detail-pair" key={field}><dt>{label(field)}</dt><dd>{invoice[field] ?? '—'}{original && original[field] !== invoice[field] && <small>Original: {original[field] ?? '—'}</small>}</dd></div>)}</dl><h3>Source references</h3><Sources sources={invoice.sources} />
          <h3>Line items</h3>{invoice.line_items.length === 0 && <p>No line items.</p>}{invoice.line_items.map((line, i) => <section className="details-line" key={i}><strong>Line {i + 1}</strong><dl className="detail-grid">{(['description', 'quantity', 'unit_price', 'amount'] as const).map(field => <div className="detail-pair" key={field}><dt>{label(field)}</dt><dd>{line[field] ?? '—'}{original?.line_items[i] && original.line_items[i][field] !== line[field] && <small>Original: {original.line_items[i][field] ?? '—'}</small>}</dd></div>)}</dl><Sources sources={line.sources} /></section>)}
          <h3>Extraction issues</h3>{[...invoice.issues, ...invoice.line_items.flatMap(line => line.issues)].map((issue, i) => <div key={i}><p>{issue.field_name}: {issue.issue_type} — {issue.message}</p><Sources sources={issue.sources} /></div>)}
        </>}
        <h3>Validation issues</h3>{!result.data.validation && <p>Validation unavailable.</p>}{issues.map((issue, i) => <div className="review-warning" key={i}><strong>{issue.code} · {issue.field}</strong><p>{issue.message}</p><p>Expected: {issue.expected_value ?? '—'} · Actual: {issue.actual_value ?? '—'} · Difference: {issue.difference ?? '—'}{issue.line_item_index !== null && ` · Line ${issue.line_item_index + 1}`}</p><Sources sources={issue.sources} /></div>)}
        <h3>Warnings</h3>{extraction?.warnings.length ? extraction.warnings.map((warning, i) => <p key={i}>{warning}</p>) : <p>No warnings.</p>}
        <h3>Correction history</h3>{result.data.corrections.length ? result.data.corrections.map(record => <details key={record.revision}><summary>Revision {record.revision} · {record.changed_at}</summary><p>{record.reason}</p><pre>{JSON.stringify(record.changes, null, 2)}</pre></details>) : <p>No corrections recorded.</p>}
      </>}
    </div><footer className="review-footer"><Dialog.Close asChild><button className="button secondary">Close</button></Dialog.Close></footer>
  </Dialog.Content></Dialog.Portal></Dialog.Root>
}
