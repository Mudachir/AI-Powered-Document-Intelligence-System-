import { apiRequest } from './client'
import type { HealthResponse } from '@/types/api'

export const getHealth = (signal?: AbortSignal) => apiRequest<HealthResponse>('health', { signal })
