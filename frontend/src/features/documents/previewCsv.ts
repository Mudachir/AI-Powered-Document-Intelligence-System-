export const previewColumns = ['Document name', 'Validation status', 'Invoice number', 'Invoice date', 'Supplier name', 'Customer name', 'Line number', 'Description', 'Quantity', 'Unit price', 'Amount', 'Subtotal', 'Tax', 'Total', 'Currency']
export type PreviewRow = { key: string; values: string[] }

export function previewCsv(rows: PreviewRow[]): string {
  const escape = (value: string) => {
    // Prevent spreadsheet formula execution, while preserving ordinary negative decimals.
    const first = [...value].find(char => char.charCodeAt(0) > 32 && !/\s/.test(char))
    const safe = first && '=+@-'.includes(first) && !/^-\d+(\.\d+)?$/.test(value) ? `'${value}` : value
    return `"${safe.replaceAll('"', '""')}"`
  }
  return [previewColumns, ...rows.map(row => row.values)].map(row => row.map(escape).join(',')).join('\r\n')
}
