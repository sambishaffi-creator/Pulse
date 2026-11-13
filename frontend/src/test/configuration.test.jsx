import React from 'react'
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, waitFor, cleanup, fireEvent, within } from '@testing-library/react'

const boss = { id: 1, name: 'Owner', email: 'o@x.com', role: 'superadmin', email_verified: true }
const student = { id: 2, name: 'Sam', email: 's@x.com', role: 'student', email_verified: true }
let currentUser = boss
const postSpy = vi.fn()

const v = (name, status, message, extra = {}) => ({ name, set: true, secret: false, required: false, value: null, status, message, where: '', ...extra })
const REPORT = {
  generated_at: '2026-10-27T10:00:00Z', environment: 'production',
  summary: { ok: 1, warn: 1, error: 1, off: 1 },
  services: [
    { id: 'database', name: 'Database', description: 'Stores everything.', status: 'ok', summary: 'Settings look correct.', can_test: true, note: '', extra: {},
      variables: [v('DATABASE_URL', 'ok', 'PostgreSQL.', { secret: true, value: 'postgresql' })] },
    { id: 'storage', name: 'File storage', description: 'Uploads.', status: 'error', summary: '1 error(s), 0 warning(s).', can_test: true, note: '', extra: {},
      variables: [v('S3_REGION', 'error', 'For Cloudflare R2 this must be exactly: auto', { value: 'Western Europe (WEUR)' }),
                  v('S3_SECRET_ACCESS_KEY', 'ok', 'Set.', { secret: true, value: null })] },
    { id: 'email', name: 'E-mail', description: 'Codes.', status: 'warn', summary: '1 warning(s).', can_test: true, note: '', extra: { outbox: { sent: 7, failed: 1 }, last_error: 'rejected' },
      variables: [v('BREVO_SENDER_EMAIL', 'warn', 'A free address (Gmail etc.)', { value: 'me@gmail.com' })] },
    { id: 'ai', name: 'AI providers (primary + fallbacks)', description: 'Questions.', status: 'off', summary: 'Not configured (optional).', can_test: true, note: '',
      extra: { providers: [{ slot: 'primary', name: 'Primary', model: 'gemini-x', host: 'g.example' }, { slot: 'fallback1', name: 'Groq', model: 'llama-x', host: 'groq.example' }] },
      variables: [v('AI_API_KEY', 'off', 'Not set.', { set: false, secret: true })] },
  ],
}

vi.mock('../api/client', () => ({
  default: {
    get: vi.fn((url) => {
      if (url === '/auth/me') return Promise.resolve({ data: { user: currentUser } })
      if (url === '/superadmin/configuration') return Promise.resolve({ data: REPORT })
      const empty = new Proxy({}, { get: (_t, key) => (typeof key === 'string' && key !== 'then' ? [] : undefined) })
      return Promise.resolve({ data: empty })
    }),
    post: (...args) => postSpy(...args),
  },
  API_URL: '/api',
}))

import App from '../App.jsx'

afterEach(() => { cleanup(); currentUser = boss; postSpy.mockReset() })

function open(user = boss) {
  currentUser = user
  localStorage.setItem('sp_user', JSON.stringify(user))
  window.history.pushState({}, '', '/superadmin/configuration')
  return render(<App />)
}

describe('Configuration screen', () => {
  it('lists every service with its status, and hides secret values', async () => {
    open()
    await waitFor(() => expect(screen.getByTestId('service-database')).toBeInTheDocument())
    expect(screen.getByTestId('service-storage')).toHaveTextContent('For Cloudflare R2 this must be exactly: auto')
    expect(screen.getByTestId('service-storage')).toHaveTextContent('Western Europe (WEUR)')   // non-secret value is visible
    expect(screen.getByTestId('service-storage')).toHaveTextContent('(set, hidden)')           // secret shows only that it is set
    expect(screen.getByTestId('service-ai')).toHaveTextContent('not set')
    expect(screen.getByTestId('outbox')).toHaveTextContent('7 sent, 1 failed')
  })

  it('runs a live test and shows the outcome', async () => {
    postSpy.mockResolvedValue({ data: { service: 'storage', status: 'error', message: 'Provided region_name is invalid', checked_at: '2026-10-27T10:01:00Z' } })
    open()
    const card = await screen.findByTestId('service-storage')
    fireEvent.click(within(card).getByRole('button', { name: /test now/i }))
    await waitFor(() => expect(screen.getByTestId('result-storage')).toHaveTextContent('Provided region_name is invalid'))
    expect(screen.getByTestId('result-storage')).toHaveTextContent('Test failed')
    expect(postSpy.mock.calls[0][0]).toBe('/superadmin/configuration/check/storage')
  })

  it('sends the test e-mail request only when asked', async () => {
    postSpy.mockResolvedValue({ data: { service: 'email', status: 'ok', message: 'handed to the provider', checked_at: '2026-10-27T10:01:00Z' } })
    open()
    const card = await screen.findByTestId('service-email')
    fireEvent.click(within(card).getByRole('button', { name: /send test e-mail to me/i }))
    await waitFor(() => expect(postSpy).toHaveBeenCalled())
    expect(postSpy.mock.calls[0][1]).toEqual({ send_test: true })
  })

  it('shows a failed test as a failure, not a crash', async () => {
    postSpy.mockRejectedValue({ response: { data: { error: 'Too many requests' } } })
    open()
    const card = await screen.findByTestId('service-database')
    fireEvent.click(within(card).getByRole('button', { name: /test now/i }))
    await waitFor(() => expect(screen.getByTestId('result-database')).toHaveTextContent('Test failed'))
  })

  it('can show only the services that need attention', async () => {
    open()
    await screen.findByTestId('service-database')
    fireEvent.click(screen.getByLabelText(/show only services that need attention/i))
    expect(screen.queryByTestId('service-database')).not.toBeInTheDocument()
    expect(screen.queryByTestId('service-ai')).not.toBeInTheDocument()
    expect(screen.getByTestId('service-storage')).toBeInTheDocument()
    expect(screen.getByTestId('service-email')).toBeInTheDocument()
  })

  it('is not reachable by a student', async () => {
    open(student)
    await waitFor(() => expect(screen.queryByTestId('service-database')).not.toBeInTheDocument())
    expect(screen.queryByText('Configuration')).not.toBeInTheDocument()
  })

  it('shows the order the AI providers are tried in, and each provider result on its own line', async () => {
    postSpy.mockResolvedValue({ data: { service: 'ai', status: 'warn', message: '1 of 2 providers failed, but AI features keep working on Groq.\nPrimary (gemini-x): The API key was rejected. (HTTP 401)\nGroq (llama-x): The AI answered in 400 ms.',
      checked_at: '2026-10-27T10:01:00Z' } })
    open()
    const card = await screen.findByTestId('service-ai')
    expect(within(card).getByTestId('provider-order')).toHaveTextContent('Primary (gemini-x) → Groq (llama-x)')
    fireEvent.click(within(card).getByRole('button', { name: /test now/i }))
    await waitFor(() => expect(screen.getByTestId('result-ai')).toHaveTextContent('Groq (llama-x): The AI answered in 400 ms.'))
    expect(screen.getByTestId('result-ai')).toHaveTextContent('Passed with a warning')
  })
})
