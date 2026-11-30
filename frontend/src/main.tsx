import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { QueryClientProvider } from '@tanstack/react-query'
import App from '@/App'
import { createQueryClient } from '@/lib/queryClient'
import './index.css'

async function start() {
  if (import.meta.env.DEV && import.meta.env.VITE_ENABLE_MOCKS === 'true') {
    const { startMocks } = await import('@/mocks/browser')
    await startMocks()
  }
  const root = document.getElementById('root')
  if (!root) throw new Error('Application root not found.')
  createRoot(root).render(<StrictMode><QueryClientProvider client={createQueryClient()}><BrowserRouter><App /></BrowserRouter></QueryClientProvider></StrictMode>)
}

void start()
