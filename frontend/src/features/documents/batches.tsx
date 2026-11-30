import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useQueries, useQueryClient } from '@tanstack/react-query'
import { getDocumentStatus } from '@/api/documents'
import { queryKeys } from '@/lib/queryClient'
import type { DocumentStatusResponse, ReprocessResponse, UploadResponse } from '@/types/api'
import { BatchContext } from './batchContext'
import { statusPollInterval, type MonitoredDocument } from './processingAggregation'

export function BatchProvider({ children }: { children: ReactNode }) {
  const [batches, setBatches] = useState<UploadResponse[]>([])
  const addBatch = (batch: UploadResponse) => setBatches(previous => {
    if (previous.some(item => item.batch_id === batch.batch_id)) return previous
    const ids = new Set(previous.flatMap(item => item.documents.map(doc => doc.document_id)))
    return [...previous, { ...batch, documents: batch.documents.filter(doc => !ids.has(doc.document_id)) }]
  })
  const client = useQueryClient()
  const initial = batches.flatMap(batch => batch.documents)
  const queries = useQueries({ queries: initial.map(item => ({
    queryKey: queryKeys.documentStatus(item.document_id),
    queryFn: ({ signal }: { signal: AbortSignal }) => getDocumentStatus(item.document_id, signal),
    retry: 1,
    refetchInterval: (query: { state: { data?: { status: string } } }) => statusPollInterval(query.state.data?.status),
    refetchOnWindowFocus: true,
  })) })
  const monitored: Record<string, MonitoredDocument> = {}
  initial.forEach((item, index) => { monitored[item.document_id] = { initial: item, status: queries[index].data, unavailable: queries[index].isError } })
  const signature = JSON.stringify(queries.map(result => result.data && [result.data.document_id, result.data.status, result.data.stage, result.data.validation_status, result.data.attempt]))
  const previousSignature = useRef('[]')
  useEffect(() => {
    if (signature === previousSignature.current) return
    previousSignature.current = signature
    const timer = setTimeout(() => {
      void client.invalidateQueries({ queryKey: ['documents'] })
      const entries = JSON.parse(signature) as ([string, string, string | null, string | null, number] | null)[]
      if (entries.some(entry => entry && statusPollInterval(entry[1]) === false && entry[4] > 1)) void client.invalidateQueries({ queryKey: ['document-results'] })
    }, 300)
    return () => clearTimeout(timer)
  }, [client, signature])
  const retryStatuses = () => { for (const item of initial) void client.refetchQueries({ queryKey: queryKeys.documentStatus(item.document_id), exact: true }) }
  const restartDocument = (response: ReprocessResponse) => {
    client.setQueryData<DocumentStatusResponse>(queryKeys.documentStatus(response.document_id), previous => previous ? { ...previous, status: 'queued', stage: null, attempt: response.attempt, error: null } : undefined)
    setBatches(previous => previous.map(batch => batch.batch_id === response.batch_id ? { ...batch, job_id: response.job_id } : batch))
    client.removeQueries({ queryKey: ['document-results', response.document_id], exact: true })
    void client.invalidateQueries({ queryKey: ['document-results'] })
    void client.invalidateQueries({ queryKey: ['documents'] })
    void client.invalidateQueries({ queryKey: queryKeys.documentStatus(response.document_id) })
  }
  return <BatchContext.Provider value={{ batches, addBatch, monitored, retryStatuses, restartDocument }}>{children}</BatchContext.Provider>
}
