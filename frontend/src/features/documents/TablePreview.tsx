import * as Dialog from '@radix-ui/react-dialog'
import { useQueries } from '@tanstack/react-query'
import { Download, Table2, X } from 'lucide-react'
import { useState } from 'react'
import { getDocumentResults } from '@/api/documents'
import { queryKeys } from '@/lib/queryClient'
import type { DocumentResultsResponse, DocumentSummary } from '@/types/api'
import { previewColumns as columns, previewCsv, type PreviewRow } from './previewCsv'

function makeRows(doc: DocumentSummary, result: DocumentResultsResponse): PreviewRow[] {
  return (result.extraction?.invoices ?? []).flatMap((invoice, invoiceIndex) => {
    const status = result.validation?.invoices.find(item => item.invoice_index === invoiceIndex)?.status ?? result.validation_status
    const lines = invoice.line_items.length ? invoice.line_items : [null]
    return lines.map((line, lineIndex) => ({
      key: `${doc.document_id}:${invoiceIndex}:${lineIndex}`,
      values: [doc.filename, status?.replaceAll('_', ' ') ?? '', invoice.invoice_number ?? '',
        invoice.invoice_date ?? '', invoice.supplier_name ?? '', invoice.customer_name ?? '',
        line ? String(lineIndex + 1) : '', line?.description ?? '', line?.quantity ?? '',
        line?.unit_price ?? '', line?.amount ?? '', invoice.subtotal ?? '', invoice.tax ?? '',
        invoice.total ?? '', invoice.currency ?? ''],
    }))
  })
}

function PreviewContents({ documents }: { documents: DocumentSummary[] }) {
  const results = useQueries({ queries: documents.map(doc => ({
    queryKey: queryKeys.documentResults(doc.document_id),
    queryFn: ({ signal }: { signal: AbortSignal }) => getDocumentResults(doc.document_id, signal),
    enabled: doc.status === 'completed' || doc.status === 'partial_success',
    retry: 1,
  })) })
  const eligible = (doc: DocumentSummary) => doc.status === 'completed' || doc.status === 'partial_success'
  const loading = results.some((result, index) => eligible(documents[index]) && result.isFetching)
  const unavailable = documents.filter((doc, index) => !eligible(doc) || results[index].isError || (!results[index].isFetching && !results[index].data?.extraction))
  const rows = documents.flatMap((doc, index) => {
    const result = results[index]
    return eligible(doc) && !result.isError && result.data ? makeRows(doc, result.data) : []
  })
  const invoiceCount = documents.reduce((count, doc, index) => count + (eligible(doc) && !results[index].isError ? results[index].data?.extraction?.invoices.length ?? 0 : 0), 0)
  const download = () => {
    const url = URL.createObjectURL(new Blob(['\ufeff', previewCsv(rows)], { type: 'text/csv;charset=utf-8' }))
    const link = document.createElement('a')
    link.href = url; link.download = 'invoice-data.csv'; link.click()
    setTimeout(() => URL.revokeObjectURL(url), 0)
  }
  return <Dialog.Portal><Dialog.Overlay className="dialog-overlay" /><Dialog.Content className="preview-dialog">
    <header className="dialog-head"><div><Dialog.Title>Invoice Data Preview</Dialog.Title><Dialog.Description>{documents.length} documents on this page · {invoiceCount} invoices · {rows.length} rows</Dialog.Description></div><Dialog.Close asChild><button className="icon-button" aria-label="Close table preview"><X size={20} /></button></Dialog.Close></header>
    <div className="preview-body">
      {loading && <p role="status">Loading document results…</p>}
      {unavailable.length > 0 && <div className="preview-notice" role="status"><p>Results unavailable for {unavailable.length} document{unavailable.length === 1 ? '' : 's'}; they are omitted from the table and CSV.</p><ul>{unavailable.map(doc => <li key={doc.document_id}>{doc.filename} ({doc.status.replaceAll('_', ' ')})</li>)}</ul>{results.some((result, index) => eligible(documents[index]) && result.isError) && <button className="text-button" onClick={() => results.forEach((result, index) => { if (eligible(documents[index]) && result.isError) void result.refetch() })}>Retry unavailable results</button>}</div>}
      {!loading && rows.length === 0 && <p>No extracted invoices are available on this page.</p>}
      {rows.length > 0 && <div className="results-scroll preview-scroll" tabIndex={0} aria-label="Invoice data table"><table><thead><tr>{columns.map(column => <th key={column} scope="col">{column}</th>)}</tr></thead><tbody>{rows.map(row => <tr key={row.key}>{row.values.map((value, index) => <td key={columns[index]}>{value || '—'}</td>)}</tr>)}</tbody></table></div>}
    </div>
    <footer className="dialog-footer"><Dialog.Close asChild><button className="button secondary">Close</button></Dialog.Close><button className="button primary" disabled={loading || rows.length === 0} onClick={download}><Download size={16} /> Download CSV</button></footer>
  </Dialog.Content></Dialog.Portal>
}

export function TablePreview({ documents, disabled }: { documents: DocumentSummary[]; disabled: boolean }) {
  const [open, setOpen] = useState(false)
  return <Dialog.Root open={open} onOpenChange={setOpen}><Dialog.Trigger asChild><button className="button secondary" disabled={disabled}><Table2 size={16} /> Table Preview</button></Dialog.Trigger>{open && <PreviewContents documents={documents} />}</Dialog.Root>
}
