import { Route, Routes } from 'react-router-dom'
import { AppLayout } from '@/layouts/AppLayout'
import { OverviewPage } from '@/pages/OverviewPage'
import { SearchDocumentsPage } from '@/pages/SearchDocumentsPage'
import { NotFoundPage } from '@/pages/NotFoundPage'

export default function App() {
  return <Routes><Route element={<AppLayout />}><Route index element={<OverviewPage />} /><Route path="documents" element={<SearchDocumentsPage />} /><Route path="*" element={<NotFoundPage />} /></Route></Routes>
}
