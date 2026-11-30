import { useQueries } from '@tanstack/react-query'
import { searchDocuments } from '@/api/documents'
import { queryKeys } from '@/lib/queryClient'
import type { DocumentSearchParams } from '@/types/api'

const filters: DocumentSearchParams[] = [
  {}, { status: 'queued' }, { status: 'processing' }, { status: 'completed' },
  { status: 'failed' }, { status: 'partial_success' }, { validation_status: 'requires_review' },
  { status: 'failed', validation_status: 'requires_review' },
  { status: 'partial_success', validation_status: 'requires_review' },
]
export function useDocumentSummary() {
  const results = useQueries({ queries: filters.map(filter => {
    const params = { ...filter, limit: 1 }
    return { queryKey: queryKeys.documents(params), queryFn: ({ signal }: { signal: AbortSignal }) => searchDocuments(params, signal) }
  }) })
  const values = results.map(result => result.isError ? undefined : result.data?.total)
  const get = (...indices: number[]) => indices.every(i => typeof values[i] === 'number') ? indices.map(i => values[i] as number) : null
  const processing = get(1, 2); const attention = get(4, 5, 6, 7, 8)
  return {
    total: values[0], processing: processing ? processing[0] + processing[1] : undefined,
    completed: values[3], attention: attention ? attention[0] + attention[1] + attention[2] - attention[3] - attention[4] : undefined,
    failed: values[4], partial: values[5], review: values[6],
    loading: results.some(result => result.isLoading), error: results.some(result => result.isError),
  }
}
