import { setupWorker } from 'msw/browser'
import { HttpNetworkFrame } from 'msw/experimental'
import { API_BASE_URL } from '@/api/client'
import { handlers } from './handlers'

export const worker = setupWorker(...handlers)

/** Pass through app navigation and assets, but reject unexpected API calls. */
export function startMocks() {
  return worker.start({
    onUnhandledFrame({ frame, defaults }) {
      if (!(frame instanceof HttpNetworkFrame)) return
      const request = new URL(frame.data.request.url)
      const api = new URL(API_BASE_URL)
      const prefix = api.pathname.replace(/\/+$/, '')
      if (request.origin === api.origin && (request.pathname === prefix || request.pathname.startsWith(`${prefix}/`))) {
        defaults.error()
      }
    },
  })
}
