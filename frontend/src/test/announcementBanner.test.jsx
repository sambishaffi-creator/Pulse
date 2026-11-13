import React from 'react'
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react'

const ANN = [
  { id: 1, title: 'Exam week', message: 'Mock exams open Monday.', severity: 'info' },
  { id: 2, title: 'Outage', message: 'Payments are down.', severity: 'critical' },
]
vi.mock('../api/client', () => ({
  default: { get: vi.fn(() => Promise.resolve({ data: { announcements: ANN } })) },
  API_URL: '/api',
}))
import AnnouncementBanner from '../components/AnnouncementBanner'

afterEach(() => { cleanup(); sessionStorage.clear() })

describe('announcement banner', () => {
  it('uses theme classes (not fixed light colours) and announces critical notices as alerts', async () => {
    render(<AnnouncementBanner />)
    await waitFor(() => expect(screen.getByText(/Mock exams open Monday/)).toBeInTheDocument())
    const info = screen.getByText(/Mock exams open Monday/).closest('.announcement')
    expect(info).toHaveClass('announcement-info')
    expect(info.getAttribute('style')).toBeNull()
    const critical = screen.getByText(/Payments are down/).closest('.announcement')
    expect(critical).toHaveClass('announcement-critical')
    expect(critical).toHaveAttribute('role', 'alert')
  })

  it('can be dismissed with a real, labelled button', async () => {
    render(<AnnouncementBanner />)
    const close = await screen.findByRole('button', { name: /dismiss announcement: exam week/i })
    fireEvent.click(close)
    await waitFor(() => expect(screen.queryByText(/Mock exams open Monday/)).not.toBeInTheDocument())
    expect(screen.getByText(/Payments are down/)).toBeInTheDocument()
  })
})
