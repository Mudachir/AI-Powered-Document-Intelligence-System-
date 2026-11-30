import { EmptyState } from '@/components/common/EmptyState'

export function OverviewPage() {
  return <><div className="page-heading"><h1>Overview</h1><p>Upload, process, review and approve your documents.</p></div><EmptyState title="No documents yet" description="Your document processing workspace will appear here." /></>
}
