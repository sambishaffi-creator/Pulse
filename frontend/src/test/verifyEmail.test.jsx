import React from 'react'
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react'

const postSpy = vi.fn()
vi.mock('../api/client', () => ({
  default: {
    get: vi.fn((url) => {
      if (url === '/auth/me') return Promise.reject({ response: { status: 401, data: {} } })
      const empty = new Proxy({}, { get: (_t, key) => (typeof key === 'string' && key !== 'then' ? [] : undefined) })
      return Promise.resolve({ data: empty })
    }),
    post: (...args) => postSpy(...args),
  },
  API_URL: '/api',
}))
import App from '../App.jsx'

afterEach(() => { cleanup(); postSpy.mockReset(); sessionStorage.clear() })

function open(email, extra = {}) {
  window.history.pushState(email ? { usr: { email, ...extra }, key: 'k1', idx: 0 } : null, '', '/verify-email')
  return render(<App />)
}

describe('verify email: resending the code', () => {
  it('shows a clearly visible Resend button and sends the email that was just registered', async () => {
    postSpy.mockResolvedValue({ data: { message: 'If that account exists and is not verified, a new code will be sent.', retry_after: 60 } })
    open('new.student@example.com')
    const button = await screen.findByRole('button', { name: /resend code/i })
    expect(button).toBeEnabled()
    expect(button).toHaveClass('resend-btn')                // a real, clearly styled button, not a faint text link
    fireEvent.click(button)
    await waitFor(() => expect(postSpy).toHaveBeenCalledWith('/auth/resend-verification', { email: 'new.student@example.com' }))
    expect(await screen.findByText(/a new code is on its way/i)).toHaveTextContent('new.student@example.com')
  })

  it('waits before another code can be requested, and counts down', async () => {
    postSpy.mockResolvedValue({ data: {} })
    open('a@b.co')
    fireEvent.click(await screen.findByRole('button', { name: /resend code/i }))
    const waiting = await screen.findByRole('button', { name: /resend code in 60s/i })
    expect(waiting).toBeDisabled()
    await waitFor(() => expect(screen.getByRole('button', { name: /resend code in 5\ds/i })).toBeDisabled(), { timeout: 3000 })
  })

  it('uses the cooldown the server reports', async () => {
    postSpy.mockResolvedValue({ data: { retry_after: 45 } })
    open('a@b.co')
    fireEvent.click(await screen.findByRole('button', { name: /resend code/i }))
    expect(await screen.findByRole('button', { name: /resend code in 45s/i })).toBeDisabled()
  })

  it('right after sign-up the countdown is already running (the server just sent the first code and ignores an early resend)', async () => {
    open('new@x.co', { codeSent: true })
    const button = await screen.findByRole('button', { name: /resend code in \d+s/i })
    expect(button).toBeDisabled()
    expect(postSpy).not.toHaveBeenCalled()
  })

  it('arriving from sign-in (no code was sent yet) lets you ask for one straight away', async () => {
    open('old@x.co')
    expect(await screen.findByRole('button', { name: /^resend code$/i })).toBeEnabled()
  })

  it('explains the hourly limit when the server says too many requests', async () => {
    postSpy.mockRejectedValue({ response: { status: 429, data: {} } })
    open('a@b.co')
    fireEvent.click(await screen.findByRole('button', { name: /resend code/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/at most 5 new codes per hour/i)
  })

  it('is disabled, with a hint, until an email address is typed', async () => {
    open(null)
    const button = await screen.findByRole('button', { name: /resend code/i })
    expect(button).toBeDisabled()
    expect(screen.getByText(/type your email address above/i)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText(/email address/i), { target: { value: 'typed@x.co' } })
    expect(button).toBeEnabled()
  })
})
