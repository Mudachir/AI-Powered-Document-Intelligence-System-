import type { DocumentStatusResponse, ProcessingStage, UploadedDocument } from '@/types/api'

export type MonitoredDocument = { initial: UploadedDocument; status?: DocumentStatusResponse; unavailable: boolean }
export const isTerminal = (status?: string) => status === 'completed' || status === 'partial_success' || status === 'failed'
export const statusPollInterval = (status?: string) => isTerminal(status) ? false : 2500
export function aggregateBatch(documents: MonitoredDocument[]) {
  const statuses = documents.map(item => item.status?.status)
  const terminal = documents.length > 0 && documents.every(item => !item.unavailable && item.status && isTerminal(item.status.status))
  const completed = statuses.filter(status => status === 'completed').length
  const failed = statuses.filter(status => status === 'failed').length
  const partial = statuses.filter(status => status === 'partial_success').length
  const active = statuses.filter(status => status === 'queued' || status === 'processing').length
  const unknown = statuses.filter(status => status === undefined).length
  const unavailable = documents.some(item => item.unavailable)
  const label = terminal ? failed === documents.length ? 'Failed' : failed || partial ? 'Finished with issues' : 'Completed'
    : unavailable ? 'Status temporarily unavailable' : statuses.some(status => status === 'processing') ? 'Processing' : 'Waiting'
  return { terminal, completed, failed, partial, active, unknown, unavailable, label }
}

export function aggregateStage(documents: MonitoredDocument[], stage: ProcessingStage) {
  const batch = aggregateBatch(documents)
  const successful = documents.filter(item => item.status?.status === 'completed').length
  const active = documents.filter(item => item.status?.status === 'processing' && item.status.stage === stage).length
  const order: ProcessingStage[] = ['document_processing', 'ai_extraction', 'financial_validation']
  const uncertain = documents.some(item => item.status && (item.status.status === 'failed' || item.status.status === 'partial_success' || (item.status.status === 'processing' && item.status.stage && order.indexOf(item.status.stage) > order.indexOf(stage))))
  // The backend can advance a failed step to a later stage. Only a completed
  // document confirms all stages; partial and failed outcomes do not.
  const label = batch.terminal ? successful === documents.length ? 'Completed' : 'Finished with issues'
    : active ? 'In progress' : batch.unavailable || batch.unknown || uncertain ? 'Status unavailable' : 'Waiting'
  return { label, successful, active }
}
