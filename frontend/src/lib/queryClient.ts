import { QueryClient } from '@tanstack/react-query'

export const queryKeys = {
  health: ['health'] as const,
  documents: (filters: object) => ['documents', filters] as const,
  documentStatus: (id: string) => ['document-status', id] as const,
  documentResults: (id: string) => ['document-results', id] as const,
}

export function createQueryClient() {
  return new QueryClient({ defaultOptions: { queries: { staleTime: 30_000, retry: 1 }, mutations: { retry: false } } })
}
