import { useBatches } from '@/features/documents/batchContext'
import { aggregateBatch, aggregateStage } from '@/features/documents/processingAggregation'
import type { ProcessingStage } from '@/types/api'
import { ExtractedData } from '@/features/documents/ExtractedData'
import { ReprocessButton } from '@/features/documents/ReprocessButton'
import { Check } from 'lucide-react'

const stages: { id: ProcessingStage; name: string; description: string }[] = [
  { id: 'document_processing', name: 'Document processing', description: 'File intake, OCR and spreadsheet parsing.' },
  { id: 'ai_extraction', name: 'AI extraction', description: 'Invoice information and line items.' },
  { id: 'financial_validation', name: 'Financial validation', description: 'Financial rules and cross-document checks.' },
]
const safeErrors: Record<string, string> = {
  DOCUMENT_PROCESSING_FAILED: 'Document processing failed.', EXTRACTION_INCOMPLETE: 'Information extraction was unsuccessful or incomplete.',
  GEMINI_CONFIGURATION_ERROR: 'Extraction service configuration is unavailable.', VALIDATION_FAILED: 'Financial validation failed.', JOB_FAILED: 'The processing job failed unexpectedly.',
}
export function ProcessingActivity() {
  const { batches, monitored, retryStatuses } = useBatches()
  if (!batches.length) return null
  return <section className="activity" aria-label="Processing activity"><header><div><h2>Processing activity</h2><p>Monitor document processing across your batches.</p></div></header>
    {[...batches].reverse().map(batch => {
      const docs = batch.documents.map(doc => monitored[doc.document_id] ?? { initial: doc, unavailable: false })
      const summary = aggregateBatch(docs)
      const valid = docs.filter(doc => doc.status?.validation_status === 'valid').length
      const review = docs.filter(doc => doc.status?.validation_status === 'requires_review').length
      const unknownValidation = docs.filter(doc => !doc.status?.validation_status || doc.status.validation_status === 'not_validated').length
      return <div key={batch.batch_id}><article className="activity-batch">
        <div className="activity-batch-heading"><div><strong>{batch.total_documents} document{batch.total_documents === 1 ? '' : 's'}</strong><small>Batch {batch.batch_id}</small></div><strong className={summary.terminal ? (summary.failed || summary.partial ? 'activity-warning' : 'activity-success') : 'activity-active'}>{summary.label}</strong></div>
        {stages.map((stage, index) => { const result = aggregateStage(docs, stage.id); return <div className="activity-stage" key={stage.id}><span className={`stage-number ${result.label === 'Completed' ? 'stage-completed' : result.label === 'Finished with issues' ? 'stage-warning' : result.label === 'In progress' ? '' : 'stage-neutral'}`}>{result.label === 'Completed' ? <Check size={16} /> : index + 1}</span><div><strong>{stage.name}</strong><small>{stage.description}</small></div><span className="stage-status">{result.label}{result.active > 0 && ` · ${result.active} active`}{result.successful > 0 && ` · ${result.successful} confirmed complete`}</span></div> })}
        <div className="activity-foot">{summary.completed} completed · {summary.active} active · {summary.partial} partial · {summary.failed} failed{summary.unknown > 0 && ` · ${summary.unknown} unconfirmed`}</div>
        {summary.terminal && <p className="activity-validation">Validation: {valid} valid · {review} require review · {unknownValidation} unavailable or not validated.</p>}
        <ul className="activity-documents">{docs.map(doc => <li key={doc.initial.document_id}><span>{doc.initial.filename}</span><span>{doc.status?.status ?? doc.initial.status}{doc.status && ` · attempt ${doc.status.attempt}`}{doc.unavailable && ' · status unavailable (last known)'}</span>{summary.terminal && (doc.status?.status === 'failed' || doc.status?.status === 'partial_success') && <ReprocessButton id={doc.initial.document_id} />}{doc.status?.error && <small>{/^[A-Z][A-Z0-9_]{0,63}$/.test(doc.status.error.code) ? doc.status.error.code : 'PROCESSING_ERROR'}: {safeErrors[doc.status.error.code] ?? 'Processing was unsuccessful or incomplete.'}</small>}</li>)}</ul>
        {summary.unavailable && <button className="button secondary" onClick={retryStatuses}>Retry status checks</button>}
      </article><ExtractedData batch={batch} /></div>
    })}
  </section>
}
