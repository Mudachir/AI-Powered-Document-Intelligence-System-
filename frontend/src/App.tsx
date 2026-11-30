import { Route, Routes } from 'react-router-dom'
import { AppLayout } from '@/layouts/AppLayout'
import { OverviewPage } from '@/pages/OverviewPage'
import { SearchDocumentsPage } from '@/pages/SearchDocumentsPage'
import { NotFoundPage } from '@/pages/NotFoundPage'
import { BatchProvider } from '@/features/documents/batches'

export default function App() {
  return <BatchProvider><Routes><Route element={<AppLayout />}><Route index element={<OverviewPage />} /><Route path="documents" element={<SearchDocumentsPage />} /><Route path="*" element={<NotFoundPage />} /></Route></Routes></BatchProvider>
}
