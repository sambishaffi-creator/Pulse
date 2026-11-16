import React from 'react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import fs from 'node:fs'
import path from 'node:path'
import { ToastProvider } from '../context/ToastContext'

const calls = []
let routes = {}
vi.mock('../api/client', () => {
  const respond = (method, url, body) => {
    calls.push({ method, url, body })
    const hit = routes[`${method} ${url.split('?')[0]}`]
    return Promise.resolve({ data: hit === undefined ? {} : hit })
  }
  const client = { get: (u) => respond('GET', u), post: (u, b) => respond('POST', u, b), put: (u, b) => respond('PUT', u, b), delete: (u) => respond('DELETE', u),
    defaults: {}, interceptors: { response: { use() {} }, request: { use() {} } } }
  return { default: client, API_URL: '/api' }
})
vi.mock('../context/AuthContext', () => ({ useAuth: () => ({ user: { id: 1, role: 'student' }, logout: vi.fn(), refreshUser: vi.fn() }) }))

import { Spinner } from '../components/UI'
import PulseLoader from '../components/PulseLoader'
import PrivacyData from '../pages/student/PrivacyData'
import Login from '../pages/Login'

const css = fs.readFileSync(path.join(path.resolve(__dirname, '..'), 'styles', 'theme.css'), 'utf8')
const wrap = (ui) => render(<MemoryRouter><ToastProvider>{ui}</ToastProvider></MemoryRouter>)
const last = (method, url) => [...calls].reverse().find((c) => c.method === method && c.url.split('?')[0] === url)

describe('pulse loader', () => {
  it('every loading state shows the heartbeat line and keeps its accessible status text', () => {
    render(<Spinner />)
    const status = screen.getByRole('status')
    expect(status).toHaveTextContent('Loading')
    expect(status.querySelector('svg.pulse-loader')).not.toBeNull()
  })
  it('draws the same wave as the logo, with a faint line and a running head', () => {
    const { container } = render(<PulseLoader />)
    expect(container.querySelectorAll('path')).toHaveLength(2)
    expect(container.querySelector('.pulse-loader-base')).not.toBeNull() && expect(container.querySelector('.pulse-loader-run')).not.toBeNull()
    expect(container.querySelector('svg').getAttribute('aria-hidden')).toBe('true')
  })
  it('beats (lub-dub), runs, and stops for reduced motion in every way it can be asked for', () => {
    expect(css).toMatch(/\.pulse-loader \{[^}]*animation: pl-beat 1\.2s[^}]*infinite/)
    expect(css).toMatch(/\.pulse-loader-run \{[^}]*animation: pl-run 1\.2s linear infinite/)
    const beat = css.match(/@keyframes pl-beat \{([^\n]*)/)[1]
    expect(beat).toContain('scaleY(1.22)'); expect(beat).toContain('scaleY(1.1)')      // lub, then a smaller dub
    expect(beat).not.toMatch(/scaleX/)                                               // taller, never wider
    expect(css).toMatch(/@media \(prefers-reduced-motion: reduce\) \{ \.pulse-loader, \.pulse-loader-run \{ animation: none; \}/)
    expect(css).toMatch(/\[data-reduce-motion=true\] \.pulse-loader/)
  })
})

describe('survey on the Privacy & Data page', () => {
  beforeEach(() => {
    calls.length = 0
    routes = {
      'GET /privacy': { ai_processing_opt_out: false, ai_available: true, ai_use: { features: [], never_sent: [] } },
      'GET /pilot/status': { participating: true, consent_text: ['I agree.'] },
      'GET /pilot/exam-results': { results: [] }, 'GET /semesters': { semesters: [] }, 'GET /pilot/survey': { survey: null, items: [] },
    }
  })
  it('appears only for people who joined the pilot', async () => {
    routes['GET /pilot/status'] = { participating: false, consent_text: ['I agree.'] }
    wrap(<PrivacyData />)
    await screen.findByText('Learning-impact pilot')
    expect(screen.queryByText('Short survey')).toBeNull()
  })
  it('sends the five ratings and the comment, and then offers to update', async () => {
    wrap(<PrivacyData />)
    await screen.findByText('Short survey')
    for (const id of ['useful', 'clear_plan', 'trust_predictions', 'easy_to_use', 'would_recommend']) fireEvent.change(screen.getByLabelText(new RegExp(`^${{ useful: 'StudyPulse helped', clear_plan: 'My study plan', trust_predictions: 'I trusted', easy_to_use: 'It was easy', would_recommend: 'I would recommend' }[id]}`)), { target: { value: '4' } })
    fireEvent.change(screen.getByLabelText(/Anything else/), { target: { value: 'Good' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send my answers' }))
    await waitFor(() => expect(last('PUT', '/pilot/survey')).toBeTruthy())
    expect(last('PUT', '/pilot/survey').body).toEqual({ useful: 4, clear_plan: 4, trust_predictions: 4, easy_to_use: 4, would_recommend: 4, comment: 'Good' })
    expect(await screen.findByRole('button', { name: 'Update my answers' })).toBeInTheDocument()
  })
  it('shows earlier answers so they can be changed', async () => {
    routes['GET /pilot/survey'] = { survey: { useful: 2, clear_plan: 3, trust_predictions: 4, easy_to_use: 5, would_recommend: 1, comment: 'Meh' }, items: [] }
    wrap(<PrivacyData />)
    await screen.findByText('Short survey')
    expect(screen.getByLabelText(/StudyPulse helped/)).toHaveValue('2')
    expect(screen.getByLabelText(/Anything else/)).toHaveValue('Meh')
    expect(screen.getByRole('button', { name: 'Update my answers' })).toBeInTheDocument()
  })
})

describe('privacy links before sign-in', () => {
  it('the sign-in page links to the privacy policy', () => {
    wrap(<Login />)
    expect(screen.getByRole('link', { name: 'Privacy' })).toHaveAttribute('href', '/privacy')
  })
})
