import { useRef, useState } from 'react'
import { AlertCircle, CheckCircle2, Clock3, FileText, Plus, ShieldCheck } from 'lucide-react'
import { useBatches } from '@/features/documents/batchContext'
import { UploadDialog } from '@/features/documents/UploadDialog'
import { useDocumentSummary } from '@/features/overview/useDocumentSummary'
import { ProcessingActivity } from '@/features/overview/ProcessingActivity'
import { useQuery } from '@tanstack/react-query'
import { getHealth } from '@/api/health'

export function OverviewPage() {
  const [open, setOpen] = useState(false); const summary = useDocumentSummary(); const { batches } = useBatches()
  const health = useQuery({ queryKey: ['health'], queryFn: () => getHealth(AbortSignal.timeout(5000)), retry: 1, refetchInterval: 30000 })
  const trigger = useRef<HTMLButtonElement | null>(null)
  const primaryTrigger = useRef<HTMLButtonElement | null>(null)
  const openDialog = (element: HTMLButtonElement) => { trigger.current = element; setOpen(true) }
  const cards = [
    { label: 'Total documents', value: summary.total, caption: 'Uploaded files', icon: FileText },
    { label: 'Processing', value: summary.processing, caption: 'Queued and in progress', icon: Clock3 },
    { label: 'Completed', value: summary.completed, caption: 'Processing completed', icon: CheckCircle2 },
    { label: 'Requires attention', value: summary.attention, caption: summary.attention === undefined ? 'Counts unavailable' : `${summary.review} review · ${summary.failed} failed · ${summary.partial} partial (may overlap)`, icon: AlertCircle },
    { label: 'Approved', value: undefined, caption: 'Available when approval is supported', icon: ShieldCheck },
  ]
  return <>
    <div className="overview-heading"><div className="page-heading"><h1>Overview</h1><p>Upload, process, review and approve your documents.</p></div><button ref={primaryTrigger} className="button primary" onClick={event => openDialog(event.currentTarget)}><Plus size={18} /> Upload Documents</button></div>
    <p className="connection-status">{import.meta.env.DEV && import.meta.env.VITE_ENABLE_MOCKS === 'true' ? 'Mock mode · ' : 'Live API · '}{health.isError ? 'Service unavailable' : health.data?.status === 'ok' ? 'Service connected' : 'Checking service'}</p>
    {summary.error && <p role="alert" className="summary-error">Some document counts are unavailable. Please try again later.</p>}
    <section className="summary-grid" aria-label="Document summary">{cards.map(({ label, value, caption, icon: Icon }) => <div className="summary-item" key={label}><div className="metric-label">{label}<Icon size={17} aria-hidden="true" /></div><strong>{value ?? (summary.loading && label !== 'Approved' ? '…' : '—')}</strong><small>{caption}</small></div>)}</section>
    {batches.length > 0 ? <ProcessingActivity /> : summary.total === 0 ? <section className="overview-empty"><div className="overview-empty-icon"><FileText size={30} /></div><h2>No documents yet</h2><p>Upload documents to begin processing and AI extraction.</p><button className="button secondary" onClick={event => openDialog(event.currentTarget)}>Upload documents</button></section> : null}
    <UploadDialog open={open} onOpenChange={setOpen} restoreFocus={() => { if (trigger.current?.isConnected) trigger.current.focus(); else primaryTrigger.current?.focus() }} />
  </>
}
