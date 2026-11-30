import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { ApiError } from '@/api/client'
import { reprocessDocument } from '@/api/documents'
import { useBatches } from './batchContext'

export function ReprocessButton({ id }: { id: string }) {
  const { restartDocument } = useBatches(); const [error, setError] = useState('')
  const mutation = useMutation({ mutationFn: () => reprocessDocument(id), retry: false, onSuccess: response => { setError(''); restartDocument(response) }, onError: failure => setError(failure instanceof ApiError && failure.status === 503 ? 'Processing queue is unavailable.' : 'Reprocessing is unavailable. The document may be ineligible or another operation may be active.') })
  return <span><button className="button secondary" disabled={mutation.isPending} onClick={() => { if (window.confirm('Reprocessing may rerun OCR and AI extraction. Continue?')) mutation.mutate() }}>{mutation.isPending ? 'Scheduling…' : 'Reprocess'}</button>{error && <small role="alert">{error}</small>}</span>
}
