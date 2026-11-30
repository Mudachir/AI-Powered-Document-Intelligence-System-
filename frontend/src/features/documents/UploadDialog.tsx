import * as Dialog from '@radix-ui/react-dialog'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Upload, X } from 'lucide-react'
import { useRef, useState } from 'react'
import { ApiError } from '@/api/client'
import { uploadDocuments } from '@/api/documents'
import { useBatches } from './batchContext'
import { EXTENSIONS, fileError, formatSize, MAX_FILES, MAX_TOTAL_SIZE, selectionErrors, type SelectedFile } from './upload'

function message(error: unknown) {
  if (error instanceof ApiError) {
    if (error.status === 413) return 'Upload limit exceeded. Check file sizes and count.'
    if (error.status === 415) return 'A file format is unsupported or does not match its content.'
    if (error.status === 503) return 'The processing queue is full or unavailable. Try again later.'
    if (error.status === 400 || error.status === 422) return 'The upload could not be validated. Check your files.'
    if (!error.status) return 'Unable to connect to the document service.'
  }
  return 'The upload could not be completed. Please try again.'
}
export function UploadDialog({ open, onOpenChange, restoreFocus }: { open: boolean; onOpenChange: (open: boolean) => void; restoreFocus: () => void }) {
  const [files, setFiles] = useState<SelectedFile[]>([])
  const input = useRef<HTMLInputElement>(null)
  const queryClient = useQueryClient(); const { addBatch } = useBatches()
  const mutation = useMutation({ mutationFn: (selected: File[]) => uploadDocuments(selected), retry: false,
    onSuccess: response => { addBatch(response); setFiles([]); onOpenChange(false); void queryClient.invalidateQueries({ queryKey: ['documents'] }) },
  })
  const add = (incoming: FileList | File[]) => setFiles(previous => {
    const next = [...previous]
    for (const file of Array.from(incoming)) {
      // Identical object references represent a repeated drop, not proof that similarly named files match.
      if (!next.some(item => item.file === file)) next.push({ id: crypto.randomUUID(), file })
    }
    return next
  })
  const close = (value: boolean) => {
    if (mutation.isPending) return
    if (!value) { setFiles([]); mutation.reset() }
    onOpenChange(value)
  }
  const problems = selectionErrors(files); const total = files.reduce((sum, item) => sum + item.file.size, 0)
  const disabled = !files.length || problems.length > 0 || files.some(item => fileError(item.file)) || mutation.isPending
  return <Dialog.Root open={open} onOpenChange={close}>
    <Dialog.Portal><Dialog.Overlay className="dialog-overlay" /><Dialog.Content className="upload-dialog" onCloseAutoFocus={event => { event.preventDefault(); restoreFocus() }} onEscapeKeyDown={event => { if (mutation.isPending) event.preventDefault() }} onPointerDownOutside={event => { if (mutation.isPending) event.preventDefault() }}>
      <div className="dialog-head"><div><Dialog.Title>Upload documents</Dialog.Title><Dialog.Description>Select documents to start AI-powered processing.</Dialog.Description></div><Dialog.Close asChild><button className="icon-button" aria-label="Close upload dialog" disabled={mutation.isPending}><X size={20} /></button></Dialog.Close></div>
      <div className="dialog-body">
        <div className="dropzone" onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); if (!mutation.isPending) add(event.dataTransfer.files) }}>
          <Upload size={30} aria-hidden="true" /><strong>Drag and drop your files here</strong><span>or select files from your computer</span>
          <button className="button secondary" type="button" onClick={() => input.current?.click()} disabled={mutation.isPending}>Browse files</button>
          <input ref={input} type="file" multiple accept={EXTENSIONS.map(ext => `.${ext}`).join(',')} className="visually-hidden" aria-label="Select documents" onChange={event => { if (event.target.files) add(event.target.files); event.target.value = '' }} />
          <small>PDF, JPG, JPEG, PNG, TIFF, TIF, XLSX, XLS, CSV</small>
        </div>
        <p className="upload-limits">Up to 10 files · 100 MiB per file · 250 MiB per batch</p>
        <div className="selection-heading"><strong>Selected files ({files.length}/{MAX_FILES})</strong><span>{formatSize(total)} / {formatSize(MAX_TOTAL_SIZE)}</span></div>
        <ul className="file-list">{files.map(item => <li key={item.id}><span className="file-badge">{item.file.name.split('.').pop()?.toUpperCase()}</span><span className="file-info"><strong title={item.file.name}>{item.file.name}</strong><small>{formatSize(item.file.size)}</small>{fileError(item.file) && <span className="error-text" role="alert">{fileError(item.file)}</span>}</span><button className="icon-button" aria-label={`Remove ${item.file.name}`} disabled={mutation.isPending} onClick={() => setFiles(current => current.filter(file => file.id !== item.id))}><X size={18} /></button></li>)}</ul>
        <div role="alert" className="error-text">{problems.map(problem => <p key={problem}>{problem}</p>)}{mutation.isError && <p>{message(mutation.error)}</p>}</div>
      </div>
      <div className="dialog-footer"><button className="button secondary" onClick={() => close(false)} disabled={mutation.isPending}>Cancel</button><button className="button primary" disabled={disabled} onClick={() => mutation.mutate(files.map(item => item.file))}>{mutation.isPending ? 'Uploading documents…' : `Upload & Process (${files.length})`}</button></div>
    </Dialog.Content></Dialog.Portal>
  </Dialog.Root>
}
