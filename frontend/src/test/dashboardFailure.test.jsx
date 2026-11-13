import React from 'react'
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup } from '@testing-library/react'

// Every data request fails, as it does while the Super Administrator has maintenance switched on (HTTP 503).
vi.mock('../api/client', () => ({
  default: {
    get: vi.fn((url) => url === '/auth/me'
      ? Promise.resolve({ data: { user: { id: 1, name: 'Test User', email: 't@x.co', role: 'student', email_verified: true } } })
      : Promise.reject({ response: { status: 503, data: { maintenance: true, error: 'Back soon.' } } })),
    post: vi.fn(() => Promise.reject({ response: { status: 503, data: {} } })),
  },
  API_URL: '/api',
}))
import App from '../App.jsx'

afterEach(cleanup)

describe('student dashboard when the server refuses (maintenance)', () => {
  it('shows a message with a retry button instead of crashing the whole app', async () => {
    window.history.pushState(null, '', '/')
    render(<App />)
    expect(await screen.findByText(/dashboard could not load/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument()
    expect(screen.queryByText(/something went wrong/i)).toBeNull()
  })
})
