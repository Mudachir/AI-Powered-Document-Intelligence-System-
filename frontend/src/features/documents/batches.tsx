import { useState, type ReactNode } from 'react'
import type { UploadResponse } from '@/types/api'
import { BatchContext } from './batchContext'

export function BatchProvider({ children }: { children: ReactNode }) {
  const [batches, setBatches] = useState<UploadResponse[]>([])
  const addBatch = (batch: UploadResponse) => setBatches(previous => {
    if (previous.some(item => item.batch_id === batch.batch_id)) return previous
    const ids = new Set(previous.flatMap(item => item.documents.map(doc => doc.document_id)))
    return [...previous, { ...batch, documents: batch.documents.filter(doc => !ids.has(doc.document_id)) }]
  })
  return <BatchContext.Provider value={{ batches, addBatch }}>{children}</BatchContext.Provider>
}
