import React from 'react'
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react'

let finished = false
const student = { id: 1, name: 'Sam', email: 's@x.com', role: 'student', email_verified: true, study_timer_enabled: true }
const pendingEntry = {
  id: 1, topic_id: 7, topic_name: 'Systems analysis', unit_name: 'IS 101', scheduled_date: '2026-10-25',
  status: 'Pending', duration_minutes: 30, extended_minutes: 0, allocated_section_id: 5,
  allocated_section: { id: 5, title: 'Fact finding', text: 'Interviews, questionnaires and observation.' },
}
// What the server really returns from POST /start: the session WITHOUT the note text.
const startedEntry = { ...pendingEntry, status: 'InProgress', started_at: new Date().toISOString().replace('Z', '') }
delete startedEntry.allocated_section

vi.mock('../api/client', () => ({
  default: {
    get: vi.fn((url) => {
      if (url === '/auth/me') return Promise.resolve({ data: { user: student } })
      if (url === '/schedule/1') return Promise.resolve({ data: { entry: finished ? { ...pendingEntry, status: 'Completed', started_at: '2026-10-25T07:00:00', actual_duration_seconds: 1800 } : pendingEntry } })
      if (url === '/schedule/1/summary') return Promise.resolve({ data: { title: 'Fact finding', key_points: [], explanations: [], examples: [], common_mistakes: [], self_check: [], practice_questions: [],
        enrichment: { label: 'Beyond your notes: AI general knowledge.', real_life_examples: ['An M-Pesa agent keeps a cash float.'], extra_facts: ['Interviews can be structured or unstructured.'] } } })
      const empty = new Proxy({}, { get: (_t, key) => (typeof key === 'string' && key !== 'then' ? [] : undefined) })
      return Promise.resolve({ data: empty })
    }),
    post: vi.fn((url) => Promise.resolve({ data: { message: 'Study session started.', entry: startedEntry } })),
  },
  API_URL: '/api',
}))

import App from '../App.jsx'

afterEach(() => { cleanup(); finished = false })

describe('study session', () => {
  it('keeps showing the allocated notes after the session is started', async () => {
    localStorage.setItem('sp_user', JSON.stringify(student))
    window.history.pushState({}, '', '/schedule/1/session')
    render(<App />)
    await waitFor(() => expect(screen.getByText(/Interviews, questionnaires and observation/)).toBeInTheDocument())
    fireEvent.click(screen.getByRole('button', { name: /start session/i }))
    await waitFor(() => expect(screen.getByRole('button', { name: /end session/i })).toBeInTheDocument())
    expect(screen.getByText(/Interviews, questionnaires and observation/)).toBeInTheDocument()
    expect(screen.getByText('Fact finding')).toBeInTheDocument()
  })

  it('shows the AI real-life examples, clearly labelled as beyond the notes', async () => {
    finished = true
    localStorage.setItem('sp_user', JSON.stringify(student))
    window.history.pushState({}, '', '/schedule/1/session')
    render(<App />)
    await waitFor(() => expect(screen.getByText(/An M-Pesa agent keeps a cash float/)).toBeInTheDocument())
    expect(screen.getByText(/Beyond your notes: AI general knowledge/)).toBeInTheDocument()
    expect(screen.getByText(/Interviews can be structured or unstructured/)).toBeInTheDocument()
  })
})
