import { createContext, useContext } from 'react'
import type { ReprocessResponse, UploadResponse } from '@/types/api'
import type { MonitoredDocument } from './processingAggregation'

export type Batches = { batches: UploadResponse[]; addBatch: (batch: UploadResponse) => void; monitored: Record<string, MonitoredDocument>; retryStatuses: () => void; restartDocument: (response: ReprocessResponse) => void }
export const BatchContext = createContext<Batches | null>(null)
export function useBatches() {
  const value = useContext(BatchContext)
  if (!value) throw new Error('BatchProvider is missing')
  return value
}
