import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import App from '@/App'
import { QueryClientProvider } from '@tanstack/react-query'
import { createQueryClient } from '@/lib/queryClient'

describe('application navigation', () => {
  it('opens overview and navigates without reloading', async () => {
    const user = userEvent.setup()
    render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/']}><App /></MemoryRouter></QueryClientProvider>)
    expect(screen.getByRole('heading', { name: 'Overview', level: 1 })).toBeInTheDocument()
    const overview = screen.getByRole('link', { name: 'Overview' })
    expect(overview).toHaveAttribute('aria-current', 'page')
    await user.click(screen.getByRole('link', { name: 'Search Documents' }))
    expect(screen.getByRole('heading', { name: 'Search Documents' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Search Documents' })).toHaveAttribute('aria-current', 'page')
    expect(overview).not.toHaveAttribute('aria-current')
  })

  it('shows a not found page and returns to overview', async () => {
    const user = userEvent.setup()
    render(<QueryClientProvider client={createQueryClient()}><MemoryRouter initialEntries={['/unknown']}><App /></MemoryRouter></QueryClientProvider>)
    expect(screen.getByRole('heading', { name: 'Page not found' })).toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'Back to Overview' }))
    expect(screen.getByRole('heading', { name: 'Overview', level: 1 })).toBeInTheDocument()
  })
})
