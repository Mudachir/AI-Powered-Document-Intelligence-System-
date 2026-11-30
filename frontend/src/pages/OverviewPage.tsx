import { useRef, useState } from 'react'
import { AlertCircle, CheckCircle2, Clock3, FileText, Plus, ShieldCheck } from 'lucide-react'
import { useBatches } from '@/features/documents/batchContext'
import { UploadDialog } from '@/features/documents/UploadDialog'
import { useDocumentSummary } from '@/features/overview/useDocumentSummary'

export function OverviewPage() {
  const [open, setOpen] = useState(false); const summary = useDocumentSummary(); const { batches } = useBatches()
  const trigger = useRef<HTMLButtonElement | null>(null)
  const openDialog = (element: HTMLButtonElement) => { trigger.current = element; setOpen(true) }
  const cards = [
    { label: 'Total documents', value: summary.total, caption: 'Uploaded files', icon: FileText },
    { label: 'Processing', value: summary.processing, caption: 'Queued and in progress', icon: Clock3 },
    { label: 'Completed', value: summary.completed, caption: 'Processing completed', icon: CheckCircle2 },
    { label: 'Requires attention', value: summary.attention, caption: summary.attention === undefined ? 'Counts unavailable' : `${summary.review} review · ${summary.failed} failed · ${summary.partial} partial (may overlap)`, icon: AlertCircle },
    { label: 'Approved', value: undefined, caption: 'Available when approval is supported', icon: ShieldCheck },
  ]
  return <>
    <div className="overview-heading"><div className="page-heading"><h1>Overview</h1><p>Upload, process, review and approve your documents.</p></div><button className="button primary" onClick={event => openDialog(event.currentTarget)}><Plus size={18} /> Upload Documents</button></div>
    {summary.error && <p role="alert" className="summary-error">Some document counts are unavailable. Please try again later.</p>}
    <section className="summary-grid" aria-label="Document summary">{cards.map(({ label, value, caption, icon: Icon }) => <div className="summary-item" key={label}><div className="metric-label">{label}<Icon size={17} aria-hidden="true" /></div><strong>{value ?? (summary.loading && label !== 'Approved' ? '…' : '—')}</strong><small>{caption}</small></div>)}</section>
    {batches.length > 0 ? <section className="accepted-panel" aria-live="polite"><h2>Upload accepted</h2><p>Documents have been accepted for background processing.</p>{batches.map(batch => <div className="accepted-batch" key={batch.batch_id}><strong>{batch.total_documents} document{batch.total_documents === 1 ? '' : 's'} accepted</strong><small>Batch {batch.batch_id}</small><ul>{batch.documents.map(doc => <li key={doc.document_id}><span>{doc.filename}</span><span>{doc.status}</span></li>)}</ul></div>)}</section> : summary.total === 0 ? <section className="overview-empty"><div className="overview-empty-icon"><FileText size={30} /></div><h2>No documents yet</h2><p>Upload documents to begin processing and AI extraction.</p><button className="button secondary" onClick={event => openDialog(event.currentTarget)}>Upload documents</button></section> : null}
    <UploadDialog open={open} onOpenChange={setOpen} restoreFocus={() => trigger.current?.focus()} />
  </>
}
