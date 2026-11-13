import React from 'react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { ToastProvider } from '../context/ToastContext'

const calls = []
let routes = {}
vi.mock('../api/client', () => {
  const respond = (method, url, body) => {
    calls.push({ method, url, body })
    const key = `${method} ${url.split('?')[0]}`
    const hit = routes[key]
    if (hit === undefined) return Promise.resolve({ data: {} })
    return typeof hit === 'function' ? hit(body) : Promise.resolve({ data: hit })
  }
  const client = {
    get: (url, cfg) => respond('GET', url, cfg?.params), post: (url, body) => respond('POST', url, body),
    patch: (url, body) => respond('PATCH', url, body), put: (url, body) => respond('PUT', url, body),
    delete: (url) => respond('DELETE', url), defaults: {}, interceptors: { response: { use() {} }, request: { use() {} } },
  }
  return { default: client, API_URL: '/api' }
})

import ExamLab from '../pages/student/ExamLab'
import Copilot from '../pages/student/Copilot'
import PaymentReview from '../pages/admin/PaymentReview'

const wrap = (ui, path = '/') => render(<MemoryRouter initialEntries={[path]}><ToastProvider>{ui}</ToastProvider></MemoryRouter>)

beforeEach(() => {
  calls.length = 0
  routes = {
    'GET /semesters': { semesters: [{ id: 1 }] },
    'GET /semesters/1/units': { units: [{ id: 7, unit_name: 'Maths' }] },
    'GET /units/7/topics': { topics: [{ id: 3, topic_name: 'Algebra' }] },
  }
})

describe('Exam Lab', () => {
  it('builds an exam, shows questions without answers, and shows graded results on submit', async () => {
    routes['GET /v13/mock-exams'] = { exams: [] }
    routes['POST /v13/mock-exams'] = { id: 11 }
    routes['POST /v13/mock-exams/11/attempt'] = {
      attempt_id: 5, remaining_seconds: 1800, answers: {},
      questions: [{ id: 1, text: 'What is 2+2?', options: ['3', '4'] }, { id: 2, text: 'Define a group.', options: null }],
    }
    routes['POST /v13/mock-exams/attempts/5/submit'] = {
      score: 50, correct: 1, question_count: 2, elapsed_seconds: 65, timed_out: false,
      results: [{ question_id: 1, question_text: 'What is 2+2?', student_answer: '4', correct_answer: '4', is_correct: true, method: 'ai' },
                { question_id: 2, question_text: 'Define a group.', student_answer: 'a set', correct_answer: 'A set with an operation', is_correct: false, partial: true }],
    }
    wrap(<ExamLab />, '/exam-lab?unit=7')
    fireEvent.click(await screen.findByRole('button', { name: /start exam/i }))
    expect(await screen.findByText('What is 2+2?')).toBeInTheDocument()
    expect(screen.getByText(/time left 30:00/i)).toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/expected|correct answer/i)          // no answers before submitting
    const create = calls.find((c) => c.method === 'POST' && c.url === '/v13/mock-exams')
    expect(create.body).toMatchObject({ unit_id: 7, mode: 'personalized', count: 15, duration_minutes: 30 })
    fireEvent.click(screen.getByLabelText('4'))
    fireEvent.click(screen.getByRole('button', { name: /submit exam/i }))
    expect(await screen.findByText(/Result: 50%/)).toBeInTheDocument()
    expect(screen.getByText(/Expected: A set with an operation/)).toBeInTheDocument()
    expect(screen.getByText(/Checked for meaning, not just matching words/)).toBeInTheDocument()
    expect(screen.getByText(/Partly correct: an important part is missing/)).toBeInTheDocument()
    const submit = calls.find((c) => c.url === '/v13/mock-exams/attempts/5/submit')
    expect(submit.body.answers).toEqual({ 1: '4' })
  })

  it('lists previous exams and offers to resume unfinished ones', async () => {
    routes['GET /v13/mock-exams'] = { exams: [
      { id: 1, unit_id: 7, mode: 'adaptive', status: 'completed', question_count: 10, best_score: 80, created_at: '2026-10-01T10:00:00' },
      { id: 2, unit_id: 7, mode: 'personalized', status: 'created', question_count: 5, best_score: null, created_at: '2026-10-02T10:00:00' },
      { id: 3, unit_id: 99, mode: 'adaptive', status: 'created', question_count: 5, best_score: null, created_at: '2026-10-03T10:00:00' }] }
    wrap(<ExamLab />, '/exam-lab?unit=7')
    expect(await screen.findByText('80%')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: /resume/i })).toHaveLength(1)          // only the unfinished exam of THIS unit
  })

  it('shows readiness with the model assumptions and limitations', async () => {
    routes['GET /v13/mock-exams'] = { exams: [] }
    routes['GET /v13/readiness/7'] = { readiness_score: 42.4, confidence: 0.3, limitations: ['Readiness is provisional because assessment evidence is limited.'], gaps: ['Algebra'] }
    routes['GET /v13/readiness/7/what-if'] = { baseline: 42.4, projected: 55.1, minutes_needed_for_target: 480, per_topic: [{ topic_id: 3, topic_name: 'Algebra', mastery: 40, projected: 60 }],
      model: 'diminishing-returns planning heuristic (not fitted to real outcomes)', assumptions: ['About 50% of study time converts into mastery.'], limitations: ['Not a prediction of the exam result.'] }
    wrap(<ExamLab />, '/exam-lab?unit=7')
    fireEvent.click(await screen.findByRole('tab', { name: /readiness/i }))
    expect(await screen.findByText(/Readiness for Maths: 42%/)).toBeInTheDocument()
    expect(screen.getByText(/provisional/)).toBeInTheDocument()
    expect(await screen.findByText(/42.4% → 55.1%/)).toBeInTheDocument()
    expect(screen.getByText(/About 480 minutes/)).toBeInTheDocument()
    expect(screen.getByText(/not fitted to real outcomes/)).toBeInTheDocument()
  })

  it('explains how little exam evidence exists', async () => {
    routes['GET /v13/mock-exams'] = { exams: [] }
    routes['GET /v13/exam-blueprint/7'] = { confidence: 0, limitations: ['No verified past-paper questions exist for this unit.'], observed_evidence: { question_count: 20, authentic_question_count: 0 }, inferred_patterns: { question_type_distribution: { multiple_choice: 12 } } }
    routes['GET /v13/curriculum-gaps/7'] = { gaps: [{ topic_id: 3, gap_type: 'weak_assessment_coverage', description: 'Only 2 question(s) are available.', severity: 0.6 }] }
    wrap(<ExamLab />, '/exam-lab?unit=7')
    fireEvent.click(await screen.findByRole('tab', { name: /exam pattern/i }))
    expect(await screen.findByText(/0 past-paper questions out of 20/)).toBeInTheDocument()
    expect(screen.getByText(/No verified past-paper questions/)).toBeInTheDocument()
    expect(screen.getByText(/Only 2 question\(s\) are available/)).toBeInTheDocument()
  })

  it('tells new users to add a unit first', async () => {
    routes['GET /semesters'] = { semesters: [] }
    wrap(<ExamLab />)
    expect(await screen.findByText(/add a semester and unit first/i)).toBeInTheDocument()
  })
})

describe('Study Copilot', () => {
  it('shows grounded answers with their confidence and an honest refusal when notes do not cover it', async () => {
    let n = 0
    routes['POST /v13/copilot'] = () => Promise.resolve({ data: n++ === 0
      ? { response: 'ATP is made in mitochondria.', grounded: true, confidence: 0.73, source_fragment_ids: [1, 2], search: 'words and meaning', limitations: ['Confidence reflects how well your material matches the question.'] }
      : { response: "I couldn't find anything about that in your uploaded material, so I won't guess.", grounded: false, confidence: 0, limitations: [] } })
    wrap(<Copilot />)
    const box = await screen.findByLabelText(/your question/i)
    fireEvent.change(box, { target: { value: 'Where is ATP made?' } })
    fireEvent.click(screen.getByRole('button', { name: /^ask$/i }))
    expect(await screen.findByText('ATP is made in mitochondria.')).toBeInTheDocument()
    expect(screen.getByText(/Grounded in 2 passage\(s\) of your notes · match confidence 73% · searched by words and meaning/)).toBeInTheDocument()
    fireEvent.change(box, { target: { value: 'Explain quarks' } })
    fireEvent.click(screen.getByRole('button', { name: /^ask$/i }))
    expect(await screen.findByText(/won't guess/)).toBeInTheDocument()
    expect(screen.getByText(/Not grounded in your notes/)).toBeInTheDocument()
    await waitFor(() => expect(calls.filter((c) => c.url === '/v13/copilot')).toHaveLength(2))
  })

  it('scopes a question to the chosen topic', async () => {
    routes['POST /v13/copilot'] = { response: 'ok', grounded: true, confidence: 0.5, source_fragment_ids: [1], limitations: [] }
    wrap(<Copilot />)
    const select = await screen.findByLabelText(/limit to topic/i)
    await screen.findByRole('option', { name: /Maths · Algebra/ })
    fireEvent.change(select, { target: { value: '3' } })
    fireEvent.change(screen.getByLabelText(/your question/i), { target: { value: 'What is a variable?' } })
    fireEvent.click(screen.getByRole('button', { name: /^ask$/i }))
    await waitFor(() => expect(calls.find((c) => c.url === '/v13/copilot')?.body).toMatchObject({ topic_id: 3, question: 'What is a variable?', mode: 'tutor' }))
  })
})

describe('Payment review', () => {
  it('lists flagged payments and approves one after confirmation', async () => {
    routes['GET /admin/payments/review'] = { payments: [{ id: 9, user_name: 'Wanjiru', user_email: 'w@x.com', amount_kes: 500, phone_number: '254700000000', mpesa_receipt: 'RCP9', note: 'Callback amount/phone did not match' }] }
    routes['POST /admin/payments/9/resolve'] = { message: 'ok' }
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    wrap(<PaymentReview />)
    expect(await screen.findByText('Wanjiru')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /approve/i }))
    await waitFor(() => expect(calls.find((c) => c.url === '/admin/payments/9/resolve')?.body).toEqual({ action: 'approve', reason: '' }))
  })

  it('does not reject without a reason', async () => {
    routes['GET /admin/payments/review'] = { payments: [{ id: 9, user_name: 'W', user_email: 'w@x.com', amount_kes: 500, phone_number: '1', mpesa_receipt: null, note: 'x' }] }
    vi.spyOn(window, 'prompt').mockReturnValue('   ')
    wrap(<PaymentReview />)
    fireEvent.click(await screen.findByRole('button', { name: /reject/i }))
    expect(calls.find((c) => c.url === '/admin/payments/9/resolve')).toBeUndefined()
  })

  it('shows an empty state', async () => {
    routes['GET /admin/payments/review'] = { payments: [] }
    wrap(<PaymentReview />)
    expect(await screen.findByText(/nothing is waiting for review/i)).toBeInTheDocument()
  })
})

import DeviceSessions from '../components/DeviceSessions'
vi.mock('../context/AuthContext', () => ({ useAuth: () => ({ logout: vi.fn() }) }))

describe('Signed-in devices', () => {
  it('lists devices, hides the sign-out button for the current one, and revokes another', async () => {
    routes['GET /profile/sessions'] = { sessions: [
      { id: 'a', current: true, device: 'Chrome on Windows', ip: '41.1.1.1', signed_in_at: '2026-10-09T10:00:00', last_seen: '2026-10-10T08:00:00' },
      { id: 'b', current: false, device: 'Safari on iPhone', ip: '41.2.2.2', signed_in_at: '2026-10-08T10:00:00', last_seen: '2026-10-09T08:00:00' }] }
    routes['DELETE /profile/sessions/b'] = { message: 'ok' }
    wrap(<DeviceSessions />)
    expect(await screen.findByText(/Chrome on Windows \(this device\)/)).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: /^sign out$/i })).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: /^sign out$/i }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.url === '/profile/sessions/b')).toBe(true))
  })
})

describe('Objectives and concept map', () => {
  it('adds, updates and removes an objective', async () => {
    let list = [{ id: 1, title: 'Solve quadratics', status: 'UNVERIFIED', description: null }]
    routes['GET /v13/mock-exams'] = { exams: [] }
    routes['GET /v13/objectives/7'] = () => Promise.resolve({ data: { objectives: list } })
    routes['POST /v13/objectives/7'] = (b) => { list = [...list, { id: 2, title: b.title, status: 'UNVERIFIED' }]; return Promise.resolve({ data: {} }) }
    routes['PATCH /v13/objectives/item/1'] = (b) => { list = list.map((o) => (o.id === 1 ? { ...o, status: b.status } : o)); return Promise.resolve({ data: {} }) }
    routes['DELETE /v13/objectives/item/2'] = () => { list = list.filter((o) => o.id !== 2); return Promise.resolve({ data: {} }) }
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    wrap(<ExamLab />, '/exam-lab?unit=7')
    fireEvent.click(await screen.findByRole('tab', { name: /objectives/i }))
    expect(await screen.findByText('Solve quadratics')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('New objective'), { target: { value: 'Prove limits' } })
    fireEvent.click(screen.getByRole('button', { name: /^add$/i }))
    expect(await screen.findByText('Prove limits')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Status of Solve quadratics'), { target: { value: 'ACHIEVED' } })
    expect(await screen.findByText(/1 of 2 achieved/)).toBeInTheDocument()
    fireEvent.click(screen.getAllByRole('button', { name: /delete/i })[1])
    await waitFor(() => expect(screen.queryByText('Prove limits')).not.toBeInTheDocument())
  })

  it('shows topics with their concepts, relations and the honest empty-state message', async () => {
    routes['GET /v13/mock-exams'] = { exams: [] }
    routes['GET /v13/knowledge-graph'] = {
      nodes: [{ id: 'topic:3', type: 'topic', topic_id: 3, label: 'Algebra', mastery: 40 }, { id: 'topic:4', type: 'topic', topic_id: 4, label: 'Calculus', mastery: 0 },
              { id: 'concept:1', type: 'concept', topic_id: 3, label: 'Variables', importance: 0.9 }, { id: 'concept:2', type: 'concept', topic_id: 3, label: 'Equations', importance: 0.5 }],
      edges: [{ from: 'concept:1', to: 'concept:2', relation: 'prerequisite_of', confidence: 0.6 }], limitations: [] }
    wrap(<ExamLab />, '/exam-lab?unit=7')
    fireEvent.click(await screen.findByRole('tab', { name: /concept map/i }))
    expect(await screen.findByText('Variables')).toBeInTheDocument()
    expect(screen.getByText('40% mastered')).toBeInTheDocument()
    expect(screen.getByText(/No concepts extracted from this topic's material yet/)).toBeInTheDocument()   // Calculus
    expect(screen.getByText(/1 relationship\(s\)/)).toBeInTheDocument()
  })
})
