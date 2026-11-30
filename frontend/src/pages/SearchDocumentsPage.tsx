import { EmptyState } from '@/components/common/EmptyState'

export function SearchDocumentsPage() {
  return <><div className="page-heading"><h1>Search Documents</h1><p>Find and inspect previously processed documents.</p></div><EmptyState title="No documents to show" description="Processed documents will appear here." /></>
}
