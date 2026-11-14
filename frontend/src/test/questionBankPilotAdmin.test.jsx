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
    const hit = routes[`${method} ${url.split('?')[0]}`]
    if (hit === undefined) return Promise.resolve({ data: {} })
    return typeof hit === 'function' ? hit(body) : Promise.resolve({ data: hit })
  }
  const client = { get: (u, c) => respond('GET', u, c?.params), post: (u, b) => respond('POST', u, b), put: (u, b) => respond('PUT', u, b),
    patch: (u, b) => respond('PATCH', u, b), delete: (u) => respond('DELETE', u), defaults: {}, interceptors: { response: { use() {} }, request: { use() {} } } }
  return { default: client, API_URL: '/api' }
})

import QuestionBank from '../pages/student/QuestionBank'
import PilotAdmin from '../pages/admin/PilotAdmin'
import HonestyNote from '../components/HonestyNote'

const wrap = (ui) => render(<MemoryRouter><ToastProvider>{ui}</ToastProvider></MemoryRouter>)
const last = (method, url) => [...calls].reverse().find((c) => c.method === method && c.url.split('?')[0] === url)

const question = { id: 5, question_text: 'What is normalisation?', question_type: 'descriptive', correct_answer: 'It reduces redundancy.',
  difficulty_level: 'Medium', alternative_answers: ['It removes duplication.'], rubric: [{ id: 'c1', weight: 2, keywords: [['redundancy', 'duplication'], 'tables'], required_any: ['redundancy'], feedback: 'Say what it removes.' }] }

async function openFirstQuestion() {
  wrap(<QuestionBank />)
  await screen.findByLabelText('Unit')
  fireEvent.change(screen.getByLabelText('Unit'), { target: { value: '7' } })
  await waitFor(() => expect(screen.getByLabelText('Topic')).not.toBeDisabled())
  fireEvent.change(screen.getByLabelText('Topic'), { target: { value: '3' } })
  fireEvent.click(await screen.findByRole('button', { name: /edit accepted answers and marking/i }))
}

beforeEach(() => {
  calls.length = 0
  routes = {
    'GET /semesters': { semesters: [{ id: 1 }] },
    'GET /semesters/1/units': { units: [{ id: 7, unit_name: 'Databases' }] },
    'GET /units/7/topics': { topics: [{ id: 3, topic_name: 'Keys' }] },
    'GET /quiz/topics/3/questions': { total: 1, page: 1, page_size: 20, questions: [question] },
  }
})

describe('Question Bank', () => {
  it('shows the saved accepted answers and rubric as plain, editable text', async () => {
    await openFirstQuestion()
    expect(screen.getByLabelText(/other correct answers/i)).toHaveValue('It removes duplication.')
    expect(screen.getByLabelText('Keywords for criterion 1')).toHaveValue('redundancy | duplication, tables')
    expect(screen.getByLabelText('Weight')).toHaveValue(2)
    expect(screen.getByLabelText(/required terms/i)).toHaveValue('redundancy')
  })

  it('saves accepted answers one per line, dropping blanks', async () => {
    await openFirstQuestion()
    fireEvent.change(screen.getByLabelText(/other correct answers/i), { target: { value: 'It removes duplication.\n\n  Fewer repeated values  ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save accepted answers' }))
    await waitFor(() => expect(last('PUT', '/quiz/questions/5/alternatives')).toBeTruthy())
    expect(last('PUT', '/quiz/questions/5/alternatives').body).toEqual({ alternatives: ['It removes duplication.', 'Fewer repeated values'] })
  })

  it('turns the typed keywords into the rubric format, with | meaning alternatives', async () => {
    await openFirstQuestion()
    fireEvent.change(screen.getByLabelText('Keywords for criterion 1'), { target: { value: 'redundancy | duplication, tables' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save rubric' }))
    await waitFor(() => expect(last('PUT', '/quiz/questions/5/rubric')).toBeTruthy())
    expect(last('PUT', '/quiz/questions/5/rubric').body.rubric).toEqual([
      { id: 'c1', weight: 2, keywords: [['redundancy', 'duplication'], 'tables'], required_any: ['redundancy'], feedback: 'Say what it removes.' }])
  })

  it('removes the rubric by sending null when every criterion is deleted', async () => {
    await openFirstQuestion()
    fireEvent.click(screen.getByRole('button', { name: 'Remove criterion 1' }))
    fireEvent.click(screen.getByRole('button', { name: 'Remove rubric' }))
    await waitFor(() => expect(last('PUT', '/quiz/questions/5/rubric')).toBeTruthy())
    expect(last('PUT', '/quiz/questions/5/rubric').body).toEqual({ rubric: null })
  })

  it('adds a criterion and caps the rubric at 8', async () => {
    await openFirstQuestion()
    for (let i = 0; i < 10; i++) { const b = screen.queryByRole('button', { name: 'Add criterion' }); if (b) fireEvent.click(b) }
    expect(screen.getAllByLabelText(/^Keywords for criterion/)).toHaveLength(8)
    expect(screen.queryByRole('button', { name: 'Add criterion' })).toBeNull()
  })

  it('tries an answer against the UNSAVED changes and shows which criteria were missed, recording nothing', async () => {
    routes['POST /quiz/questions/5/grade-preview'] = { recorded: false, result: { confidence: 0.5, is_correct: false, matched_reference: 0, human_review_recommended: true,
      signals: { negation_capped: true }, criteria: [{ id: 'c1', score: 1, met: true, feedback: '' }, { id: 'c2', score: 0, met: false, feedback: 'Name the tables.' }] } }
    await openFirstQuestion()
    fireEvent.change(screen.getByLabelText('Sample answer'), { target: { value: 'it does not reduce redundancy' } })
    fireEvent.click(screen.getByRole('button', { name: 'Mark this answer' }))
    expect(await screen.findByText(/does not count as correct/)).toBeInTheDocument()
    expect(screen.getByText(/c2: 0% – Name the tables\./)).toBeInTheDocument()
    expect(screen.getByText(/more negation than the model answer/)).toBeInTheDocument()
    const sent = last('POST', '/quiz/questions/5/grade-preview').body
    expect(sent.answer).toBe('it does not reduce redundancy')
    expect(sent.alternatives).toEqual(['It removes duplication.'])
    expect(sent.rubric[0].keywords).toEqual([['redundancy', 'duplication'], 'tables'])
  })

  it('does not enable "Mark this answer" for an empty sample', async () => {
    await openFirstQuestion()
    expect(screen.getByRole('button', { name: 'Mark this answer' })).toBeDisabled()
  })

  it('tells a student with no questions what to do', async () => {
    routes['GET /quiz/topics/3/questions'] = { total: 0, questions: [] }
    wrap(<QuestionBank />)
    await screen.findByLabelText('Unit')
    fireEvent.change(screen.getByLabelText('Unit'), { target: { value: '7' } })
    await waitFor(() => expect(screen.getByLabelText('Topic')).not.toBeDisabled())
    fireEvent.change(screen.getByLabelText('Topic'), { target: { value: '3' } })
    expect(await screen.findByText(/no questions yet/i)).toBeInTheDocument()
  })
})

describe('Pilot management', () => {
  const person = { user_id: 9, name: 'Amina', email: 'a@x.com', cohort: 'pilot', withdrawn: false, exam_results: 1 }
  beforeEach(() => {
    routes['GET /pilot/admin/participants'] = { participants: [person, { ...person, user_id: 10, name: 'Brian', withdrawn: true }], cohorts: ['pilot', 'control'] }
    routes['GET /pilot/admin/comparison-scores'] = { count: 2, scores: [] }
    routes['GET /pilot/admin/summary'] = { caveats: ['Only 3 result(s).'], comparison: { result: { n_a: 6, n_b: 6, mean_a: 73.3, mean_b: 63.2, difference: 10.2, ci_low: 3.8, ci_high: 16.5, confidence: 0.95, cohens_d: 2.07, ci_excludes_zero: true } } }
  })

  it('lists participants with a group selector and marks withdrawn students as excluded', async () => {
    wrap(<PilotAdmin />)
    expect(await screen.findByText('Amina')).toBeInTheDocument()
    expect(screen.getByText('Withdrawn (excluded)')).toBeInTheDocument()
    expect(screen.getByLabelText('Group for Amina')).toHaveValue('pilot')
  })

  it('moves a student to the control group', async () => {
    wrap(<PilotAdmin />)
    fireEvent.change(await screen.findByLabelText('Group for Amina'), { target: { value: 'control' } })
    await waitFor(() => expect(last('PUT', '/pilot/admin/participants/9/cohort')).toBeTruthy())
    expect(last('PUT', '/pilot/admin/participants/9/cohort').body).toEqual({ cohort: 'control' })
  })

  it('adds pasted comparison scores and offers to remove them', async () => {
    wrap(<PilotAdmin />)
    const box = await screen.findByLabelText('Scores')
    expect(screen.getByRole('button', { name: 'Add scores' })).toBeDisabled()
    fireEvent.change(box, { target: { value: '62\n48, 40' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add scores' }))
    await waitFor(() => expect(last('POST', '/pilot/admin/comparison-scores')).toBeTruthy())
    expect(last('POST', '/pilot/admin/comparison-scores').body).toEqual({ scores: '62\n48, 40' })
    expect(screen.getByRole('button', { name: 'Remove all 2 scores' })).toBeInTheDocument()
  })

  it('reads the group comparison in plain words, with its limits', async () => {
    wrap(<PilotAdmin />)
    expect(await screen.findByText(/difference is/i)).toHaveTextContent('+10.2 points')
    expect(screen.getByText(/does not include zero/)).toBeInTheDocument()
    expect(screen.getByText(/association, not proof/)).toBeInTheDocument()
    expect(screen.getByText('Only 3 result(s).')).toBeInTheDocument()
  })

  it('says when the interval includes zero', async () => {
    routes['GET /pilot/admin/summary'] = { caveats: [], comparison: { result: { n_a: 5, n_b: 5, mean_a: 60, mean_b: 59, difference: 1, ci_low: -8, ci_high: 10, confidence: 0.95, cohens_d: 0.1, ci_excludes_zero: false } } }
    wrap(<PilotAdmin />)
    expect(await screen.findByText(/cannot tell the groups apart/)).toBeInTheDocument()
  })

  it('says each group needs 2 scores when there is no comparison yet', async () => {
    routes['GET /pilot/admin/summary'] = { caveats: [], comparison: { result: null } }
    wrap(<PilotAdmin />)
    expect(await screen.findByText(/each group needs at least 2/)).toBeInTheDocument()
  })
})

describe('Honesty note', () => {
  it('says what the figure is, and flags that it is not yet calibrated', () => {
    render(<HonestyNote interpretation="Not a probability." calibration={{ status: 'insufficient_calibration_data', message: 'Not yet checked (0 of 30 needed).' }} />)
    expect(screen.getByRole('note')).toHaveTextContent('Not a probability.')
    expect(screen.getByText('Not yet calibrated')).toBeInTheDocument()
  })
  it('shows a different badge once compared with real results, and nothing when there is nothing to say', () => {
    const { container, rerender } = render(<HonestyNote calibration={{ status: 'compared_with_real_results', message: 'Compared with 31 results.' }} />)
    expect(screen.getByText('Compared with real results')).toBeInTheDocument()
    rerender(<HonestyNote />)
    expect(container).toBeEmptyDOMElement()
  })
})
