export const MIB = 1024 * 1024
export const MAX_FILES = 10
export const MAX_FILE_SIZE = 100 * MIB
export const MAX_TOTAL_SIZE = 250 * MIB
export const EXTENSIONS = ['pdf', 'jpg', 'jpeg', 'png', 'tiff', 'tif', 'xlsx', 'xls', 'csv']
export type SelectedFile = { id: string; file: File }
export function fileError(file: Pick<File, 'name' | 'size'>): string | null {
  const ext = file.name.includes('.') ? file.name.split('.').pop()?.toLowerCase() : ''
  if (!ext || !EXTENSIONS.includes(ext)) return 'This file format is not supported.'
  if (!file.size) return 'Empty files cannot be uploaded.'
  if (file.size > MAX_FILE_SIZE) return 'This file exceeds the 100 MiB size limit.'
  return null
}
export function selectionErrors(files: SelectedFile[]): string[] {
  const errors: string[] = []
  if (files.length > MAX_FILES) errors.push('A maximum of 10 files can be uploaded at once.')
  if (files.reduce((sum, item) => sum + item.file.size, 0) > MAX_TOTAL_SIZE) errors.push('The combined file size exceeds 250 MiB.')
  return errors
}
export function formatSize(bytes: number) {
  return bytes < MIB ? `${(bytes / 1024).toFixed(1)} KiB` : `${(bytes / MIB).toFixed(1)} MiB`
}
