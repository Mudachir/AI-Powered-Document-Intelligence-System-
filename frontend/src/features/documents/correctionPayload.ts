import type { CorrectionRequest, ExtractedInvoice, InvoiceCorrectionFields, LineItemCorrectionFields } from '@/types/api'

export const invoiceFields = ['invoice_number', 'invoice_date', 'supplier_name', 'customer_name', 'subtotal', 'tax', 'total', 'currency'] as const
export const lineFields = ['description', 'quantity', 'unit_price', 'amount'] as const
export type Draft = { fields: Record<typeof invoiceFields[number], string | null>; lines: Record<typeof lineFields[number], string | null>[] }
export function makeDraft(invoice: ExtractedInvoice): Draft {
  return { fields: Object.fromEntries(invoiceFields.map(key => [key, invoice[key]])) as Draft['fields'], lines: invoice.line_items.map(line => Object.fromEntries(lineFields.map(key => [key, line[key]])) as Draft['lines'][number]) }
}
export function buildCorrection(invoice: ExtractedInvoice, draft: Draft, revision: number, invoiceIndex: number, reason: string): CorrectionRequest | null {
  const fields: InvoiceCorrectionFields = {}
  for (const key of invoiceFields) if (draft.fields[key] !== invoice[key]) fields[key] = draft.fields[key]
  const line_item_updates = draft.lines.flatMap((line, index) => {
    const changes: LineItemCorrectionFields = {}
    for (const key of lineFields) if (line[key] !== invoice.line_items[index][key]) changes[key] = line[key]
    return Object.keys(changes).length ? [{ line_item_index: index, fields: changes }] : []
  })
  if (!Object.keys(fields).length && !line_item_updates.length) return null
  return { revision, invoice_index: invoiceIndex, fields, line_item_updates, reason: reason.trim() }
}
export function validDraft(draft: Draft) {
  const decimal = /^-?(?:\d+(?:\.\d*)?|\.\d+)$/
  const numeric = [draft.fields.subtotal, draft.fields.tax, draft.fields.total, ...draft.lines.flatMap(line => [line.quantity, line.unit_price, line.amount])]
  return numeric.every(value => value === null || decimal.test(value)) && (draft.fields.invoice_date === null || /^\d{4}-\d{2}-\d{2}$/.test(draft.fields.invoice_date))
}
