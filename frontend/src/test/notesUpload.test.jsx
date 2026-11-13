import React from 'react'
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react'

const student = { id: 1, name: 'Sam', email: 's@x.com', role: 'student', email_verified: true }
let uploadsCalls = 0
const postSpy = vi.fn()

vi.mock('../api/client', () => ({
  default: {
    get: vi.fn((url) => {
      if (url === '/auth/me') return Promise.resolve({ data: { user: student } })
      if (url === '/topics/1/uploads') {
        uploadsCalls += 1
        // First load: still processing. Later loads: finished.
        const status = uploadsCalls <= 2 ? 'Processing' : 'Completed'
        return Promise.resolve({ data: { uploads: [{ id: 1, file_name: 'notes.pdf', status, upload_date: '2026-10-25T08:00:00' }] } })
      }
      if (url === '/topics/1/questions/summary') return Promise.resolve({ data: { total: uploadsCalls <= 2 ? 0 : 42, by_type: { recall: 42 } } })
      const empty = new Proxy({}, { get: (_t, key) => (typeof key === 'string' && key !== 'then' ? [] : undefined) })
      return Promise.resolve({ data: empty })
    }),
    post: (...args) => postSpy(...args),
  },
  API_URL: '/api',
}))

import App from '../App.jsx'

afterEach(() => { cleanup(); uploadsCalls = 0; postSpy.mockReset() })

describe('notes upload', () => {
  it('uses a long timeout for the upload and keeps checking until processing finishes (no false "something went wrong")', async () => {
    postSpy.mockResolvedValue({ data: { message: 'Upload received. Your notes are being processed.', processing: true }, status: 202 })
    localStorage.setItem('sp_user', JSON.stringify(student))
    window.history.pushState({}, '', '/topics/1/notes')
    render(<App />)
    await waitFor(() => expect(screen.getByTestId('processing-note')).toBeInTheDocument())
    // while it is processing the page keeps asking the server by itself ...
    await waitFor(() => expect(screen.queryByTestId('processing-note')).not.toBeInTheDocument(), { timeout: 12000 })
    // ... and ends up showing the finished result without any error message.
    expect(screen.getAllByText('42').length).toBeGreaterThan(0)
    expect(screen.queryByText(/something went wrong/i)).not.toBeInTheDocument()
  }, 20000)

  it('sends the upload with a timeout longer than the old 20 seconds', async () => {
    uploadsCalls = 10 // already completed: no polling needed
    postSpy.mockResolvedValue({ data: { message: 'ok' }, status: 202 })
    localStorage.setItem('sp_user', JSON.stringify(student))
    window.history.pushState({}, '', '/topics/1/notes')
    const { container } = render(<App />)
    await waitFor(() => expect(container.querySelector('input[type="file"]')).toBeInTheDocument())
    const file = new File(['hello'], 'notes.pdf', { type: 'application/pdf' })
    fireEvent.change(container.querySelector('input[type="file"]'), { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: /upload & process/i }))
    await waitFor(() => expect(postSpy).toHaveBeenCalled())
    expect(postSpy.mock.calls[0][2].timeout).toBeGreaterThan(20000)
  })
})
