import * as Dialog from '@radix-ui/react-dialog'
import { useRef, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '@/api/client'
import { correctDocument, getDocumentResults } from '@/api/documents'
import type { DocumentResultsResponse } from '@/types/api'
import { buildCorrection, invoiceFields, lineFields, makeDraft, validDraft } from './correctionPayload'

const labels: Record<string, string> = { invoice_number: 'Invoice number', invoice_date: 'Invoice date', supplier_name: 'Supplier name', customer_name: 'Customer name', subtotal: 'Subtotal', tax: 'Tax', total: 'Total', currency: 'Currency', description: 'Description', quantity: 'Quantity', unit_price: 'Unit price', amount: 'Amount' }
export function ReviewDrawer({ result, invoiceIndex, close, unavailableReason }: { result: DocumentResultsResponse; invoiceIndex: number; close: () => void; unavailableReason?: string }) {
  const client = useQueryClient(); const [index, setIndex] = useState(invoiceIndex)
  const [baseline, setBaseline] = useState(result); const [draft, setDraft] = useState(() => makeDraft(result.extraction!.invoices[invoiceIndex])); const [reason, setReason] = useState('')
  const [message, setMessage] = useState(''); const [latest, setLatest] = useState<DocumentResultsResponse | null>(null)
  const [conflict, setConflict] = useState(false); const trigger = useRef(document.activeElement instanceof HTMLElement ? document.activeElement : null)
  const invoice = baseline.extraction!.invoices[index]; const original = baseline.original_extraction?.invoices[index]
  const issues = [...(baseline.validation?.issues ?? []), ...(baseline.validation?.invoices.find(item => item.invoice_index === index)?.issues ?? [])].filter((issue, position, all) => all.findIndex(other => JSON.stringify(other) === JSON.stringify(issue)) === position)
  const payload = buildCorrection(invoice, draft, baseline.revision, index, reason)
  const approval = baseline.approvals?.filter(item => item.invoice_index === index).at(-1)
  const stale = conflict || !!latest || result.revision !== baseline.revision
  const mutation = useMutation({ mutationFn: (approve: boolean) => correctDocument(baseline.document_id, approve ? { revision: baseline.revision, invoice_index: index, reason: reason.trim(), approve: true } : payload!), retry: false,
    onSuccess: async (response, approve) => {
      setMessage(approve ? 'Approval saved. Refreshing validation…' : 'Correction saved. Refreshing validation…')
      for (const id of response.affected_document_ids) { void client.invalidateQueries({ queryKey: ['document-status', id] }); if (id !== baseline.document_id) void client.invalidateQueries({ queryKey: ['document-results', id] }) }
      void client.invalidateQueries({ queryKey: ['documents'] })
      try {
        const fresh = await getDocumentResults(baseline.document_id)
        client.setQueryData(['document-results', baseline.document_id], fresh)
        setBaseline(fresh); setDraft(makeDraft(fresh.extraction!.invoices[index])); setReason(''); setLatest(null); setConflict(false); setMessage(approve ? 'Approval saved and validation refreshed.' : 'Correction saved and validation refreshed.')
      } catch { setMessage(approve ? 'Approval saved, but refreshed results are unavailable. Reload results before editing again.' : 'Correction saved, but refreshed results are unavailable. Reload results before editing again.'); setConflict(true) }
    },
    onError: async error => {
      if (error instanceof ApiError && error.status === 409 && error.code === 'REVISION_CONFLICT') {
        setConflict(true)
        setMessage('The result revision changed. Review the latest values before applying your edits.')
        try { const fresh = await getDocumentResults(baseline.document_id); setLatest(fresh); client.setQueryData(['document-results', baseline.document_id], fresh) } catch { setMessage('The result revision changed, but the latest results could not be loaded. Your edits are preserved.') }
      } else if (error instanceof ApiError && error.code === 'APPROVAL_BLOCKED') setMessage('Resolve the validation issues before approving this invoice.')
      else setMessage('The request could not be saved. Your edits are preserved.')
    },
  })
  const updateField = (key: typeof invoiceFields[number], value: string) => setDraft(current => ({ ...current, fields: { ...current.fields, [key]: value === '' ? null : value } }))
  const updateLine = (line: number, key: typeof lineFields[number], value: string) => setDraft(current => ({ ...current, lines: current.lines.map((item, i) => i === line ? { ...item, [key]: value === '' ? null : value } : item) }))
  const switchInvoice = (next: number) => { if (payload && !window.confirm('Discard unsaved changes and switch invoice?')) return; setIndex(next); setDraft(makeDraft(baseline.extraction!.invoices[next])); setReason(''); setMessage('') }
  const acceptLatest = () => {
    const fresh = latest ?? result; const next = fresh.extraction?.invoices[index]
    if (!next || fresh.revision === baseline.revision || next.line_items.length !== invoice.line_items.length) { setMessage('Latest values are unavailable or line items changed. Your edits are preserved.'); return }
    const rebased = makeDraft(next)
    for (const key of invoiceFields) if (draft.fields[key] !== invoice[key]) rebased.fields[key] = draft.fields[key]
    for (let i = 0; i < draft.lines.length; i++) for (const key of lineFields) if (draft.lines[i][key] !== invoice.line_items[i][key]) rebased.lines[i][key] = draft.lines[i][key]
    setDraft(rebased); setBaseline(fresh); setLatest(null); setConflict(false); setMessage('Latest saved values loaded. Review your edits before saving.')
  }
  const reloadLatest = async () => { try { const fresh = await getDocumentResults(baseline.document_id); setLatest(fresh); client.setQueryData(['document-results', baseline.document_id], fresh) } catch { setMessage('Latest results are unavailable. Your edits are preserved.') } }
  const renderIssue = (issue: { code: string; field: string; message: string; expected_value: string | null; actual_value: string | null; difference: string | null; line_item_index: number | null; sources: { page_numbers: number[]; sheet_name: string | null; row_start: number | null; row_end: number | null }[] }, key: string) => <li key={key}><strong>{issue.code} · {issue.field}</strong><p>{issue.message}</p><small>Expected: {issue.expected_value ?? '—'} · Actual: {issue.actual_value ?? '—'} · Difference: {issue.difference ?? '—'}{issue.line_item_index !== null && ` · Line ${issue.line_item_index + 1}`}</small>{issue.sources.map((source, i) => <small key={i}> {source.page_numbers.length > 0 && `Pages ${source.page_numbers.join(', ')}`} {source.sheet_name && `Sheet ${source.sheet_name}`} {source.row_start && `Rows ${source.row_start}${source.row_end ? `–${source.row_end}` : ''}`}</small>)}</li>
  return <Dialog.Root open onOpenChange={open => { if (!open && !mutation.isPending) { if (payload && !window.confirm('Discard unsaved changes?')) return; close() } }}><Dialog.Portal><Dialog.Overlay className="dialog-overlay" /><Dialog.Content className="review-drawer" onCloseAutoFocus={event => { event.preventDefault(); trigger.current?.focus() }} onEscapeKeyDown={event => { if (mutation.isPending) event.preventDefault() }} onPointerDownOutside={event => { if (mutation.isPending) event.preventDefault() }}>
    <header className="review-header"><div><Dialog.Title>Review extracted data</Dialog.Title><Dialog.Description>{baseline.filename} · Revision {baseline.revision} · {baseline.status} · {baseline.validation_status ?? 'not validated'}</Dialog.Description></div><Dialog.Close asChild><button className="icon-button" aria-label="Close review" disabled={mutation.isPending}>×</button></Dialog.Close></header>
    <div className="review-body">
      {baseline.extraction!.invoices.length > 1 && <label>Invoice<select value={index} onChange={event => switchInvoice(Number(event.target.value))}>{baseline.extraction!.invoices.map((_, i) => <option key={i} value={i}>Invoice {i + 1}</option>)}</select></label>}
      {unavailableReason && <p role="alert" className="review-warning">{unavailableReason}</p>}{message && <p role="status">{message}</p>}{stale && <div className="review-warning"><p>Review the latest saved values before continuing. Your edits have not been replaced.</p>{conflict && !latest && <button className="button secondary" onClick={() => void reloadLatest()}>Reload latest results</button>}{(latest || result.revision !== baseline.revision) && <button className="button secondary" onClick={acceptLatest}>Review latest values and keep edits</button>}</div>}
      {latest && <details><summary>Latest backend values</summary><pre>{JSON.stringify(latest.extraction?.invoices[index], null, 2)}</pre></details>}
      <h3>Validation issues</h3><ul className="review-issues">{issues.map((issue, i) => renderIssue(issue, `issue${i}`))}</ul>
      {!baseline.validation && <p>Validation unavailable.</p>}
      <h3>Extraction information</h3>{baseline.extraction!.warnings.map((warning, i) => <p key={i}>{warning}</p>)}{[...invoice.issues, ...invoice.line_items.flatMap(line => line.issues)].map((issue, i) => <p key={i}>{issue.field_name}: {issue.issue_type} — {issue.message}{issue.sources.map((source, j) => <small key={j}> {source.page_numbers.length > 0 && `Pages ${source.page_numbers.join(', ')}`} {source.sheet_name && `Sheet ${source.sheet_name}`} {source.row_start && `Rows ${source.row_start}${source.row_end ? `–${source.row_end}` : ''}`}</small>)}</p>)}
      <h3>Invoice information</h3><div className="review-grid">{invoiceFields.map(key => <label key={key}>{labels[key]}<input aria-label={labels[key]} value={draft.fields[key] ?? ''} onChange={event => updateField(key, event.target.value)} />{original && original[key] !== draft.fields[key] && <small>Original: {original[key] ?? '—'} · Saved: {invoice[key] ?? '—'}</small>}</label>)}</div>
      <h3>Line items</h3>{draft.lines.length === 0 && <p>No line items.</p>}{draft.lines.map((line, i) => <fieldset className="review-grid" key={i}><legend>Line {i + 1}</legend>{lineFields.map(key => <label key={key}>{labels[key]}<input aria-label={`Line ${i + 1} ${labels[key]}`} value={line[key] ?? ''} onChange={event => updateLine(i, key, event.target.value)} />{original?.line_items[i] && original.line_items[i][key] !== line[key] && <small>Original: {original.line_items[i][key] ?? '—'} · Saved: {invoice.line_items[i][key] ?? '—'}</small>}</label>)}</fieldset>)}
      <h3>Correction history</h3>{baseline.corrections.length === 0 ? <p>No corrections recorded.</p> : baseline.corrections.map(record => <details key={record.revision}><summary>Revision {record.revision} · {record.changed_at}</summary><p>{record.reason}</p><pre>{JSON.stringify(record.changes, null, 2)}</pre></details>)}
      <label>Correction reason<input value={reason} onChange={event => setReason(event.target.value)} /></label>{!validDraft(draft) && <p role="alert">Enter valid decimal values and an ISO date.</p>}
      <p>Invoice approval: {approval?.approved ? 'Approved' : 'Not approved'}</p>
    </div><footer className="review-footer"><Dialog.Close asChild><button className="button secondary" disabled={mutation.isPending}>Cancel</button></Dialog.Close><button className="button secondary" disabled={mutation.isPending} onClick={() => { setDraft(makeDraft(invoice)); setReason('') }}>Reset changes</button><button className="button primary" disabled={!payload || !reason.trim() || !validDraft(draft) || stale || !!unavailableReason || mutation.isPending} onClick={() => mutation.mutate(false)}>{mutation.isPending ? 'Saving…' : 'Save & Revalidate'}</button><button className="button secondary" disabled={!!payload || !reason.trim() || !baseline.validation || baseline.validation.extraction_status !== 'success' || issues.length > 0 || stale || !!unavailableReason || mutation.isPending || !!approval?.approved} onClick={() => mutation.mutate(true)}>Approve invoice</button></footer>
  </Dialog.Content></Dialog.Portal></Dialog.Root>
}
