import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterAll, afterEach, beforeAll, vi } from 'vitest'
import { fetch, FormData, Headers, Request, Response } from 'undici'
import { File, Blob } from 'node:buffer'
import { server } from '@/mocks/server'
import { resetMockDocuments } from '@/mocks/handlers'

vi.stubGlobal('fetch', fetch)
vi.stubGlobal('FormData', FormData)
vi.stubGlobal('Headers', Headers)
vi.stubGlobal('Request', Request)
vi.stubGlobal('Response', Response)
vi.stubGlobal('File', File)
vi.stubGlobal('Blob', Blob)
beforeAll(() => server.listen({ onUnhandledFrame: 'error' }))
afterEach(() => { cleanup(); server.resetHandlers(); resetMockDocuments() })
afterAll(() => server.close())
