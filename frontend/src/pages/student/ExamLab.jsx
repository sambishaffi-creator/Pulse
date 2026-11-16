import React, { useCallback, useEffect, useRef, useState } from 'react'
import HonestyNote from '../../components/HonestyNote'
import { parseServerTime } from '../../utils/serverTime'
import { useSearchParams } from 'react-router-dom'
import client from '../../api/client'
import { PageHeader, Spinner, EmptyState, ProgressBar } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'
import PastPapers from '../../components/PastPapers'

const MODES = [
  ['personalized', 'Personalized', 'Covers every topic, with more questions from your weaker ones.'],
  ['adaptive', 'Adaptive', 'Concentrates heavily on your weakest topics.'],
  ['authentic-only', 'Past papers only', 'Only questions from past papers (yours, or verified by StudyPulse).'],
]

const fmt = (s) => `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`

function MockExam({ unit }) {
  const { showToast } = useToast()
  const [form, setForm] = useState({ mode: 'personalized', count: 15, duration_minutes: 30 })
  const [exams, setExams] = useState([])
  const [attempt, setAttempt] = useState(null)       // the exam being taken
  const [answers, setAnswers] = useState({})
  const [remaining, setRemaining] = useState(0)
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(false)
  const dirty = useRef(false)
  const submitting = useRef(false)
  const answersRef = useRef({})
  answersRef.current = answers

  const loadExams = useCallback(() => {
    client.get('/v13/mock-exams').then((r) => setExams((r.data.exams || []).filter((e) => e.unit_id === unit.id)))
      .catch(() => {})
  }, [unit.id])
  useEffect(() => { loadExams() }, [loadExams])

  const begin = (data) => {
    setAttempt(data); setAnswers(data.answers || {}); setRemaining(data.remaining_seconds); setResult(null)
    dirty.current = false; submitting.current = false
  }

  const create = async () => {
    setBusy(true)
    try {
      const made = await client.post('/v13/mock-exams', { unit_id: unit.id, ...form, count: Number(form.count), duration_minutes: Number(form.duration_minutes) })
      const started = await client.post(`/v13/mock-exams/${made.data.id}/attempt`)
      begin(started.data)
    } catch (e) { showToast(extractErrorMessage(e), 'error') } finally { setBusy(false) }
  }

  const resume = async (examId) => {
    try { begin((await client.post(`/v13/mock-exams/${examId}/attempt`)).data) }
    catch (e) { showToast(extractErrorMessage(e), 'error') }
  }

  const save = useCallback(async () => {
    if (!attempt || !dirty.current || submitting.current) return
    dirty.current = false
    try { await client.patch(`/v13/mock-exams/attempts/${attempt.attempt_id}`, { answers: answersRef.current }) }
    catch (e) { dirty.current = true; if (e.response?.data?.expired) setRemaining(0) }
  }, [attempt])

  const submit = useCallback(async () => {
    if (!attempt || submitting.current) return
    submitting.current = true
    try {
      const r = await client.post(`/v13/mock-exams/attempts/${attempt.attempt_id}/submit`, { answers: answersRef.current })
      setResult(r.data); setAttempt(null); loadExams()
    } catch (e) { submitting.current = false; showToast(extractErrorMessage(e), 'error') }
  }, [attempt, loadExams, showToast])

  // countdown, autosave and auto-submit when time runs out
  useEffect(() => {
    if (!attempt) return undefined
    const tick = setInterval(() => setRemaining((s) => Math.max(0, s - 1)), 1000)
    const saver = setInterval(() => { save() }, 15000)
    return () => { clearInterval(tick); clearInterval(saver) }
  }, [attempt, save])
  useEffect(() => { if (attempt && remaining === 0) submit() }, [attempt, remaining, submit])

  const setAnswer = (id, value) => { dirty.current = true; setAnswers((a) => ({ ...a, [id]: value })) }

  if (result) {
    return <div className="card">
      <h3>Result: {result.score}%</h3>
      <p>{result.correct} of {result.question_count} correct in {fmt(result.elapsed_seconds)}.
        {result.timed_out && ' Time ran out, so only answers saved before the deadline were marked.'}</p>
      <p className="card-subtitle">This result now counts as assessment evidence in your learner model, so your priorities and readiness have been updated.</p>
      <div className="stack">{result.results.map((r) => <div className="list-row" key={r.question_id}>
        <div><strong>{r.question_text}</strong>
          <small>Your answer: {r.student_answer || <em>(no answer)</em>}</small>
          {(!r.is_correct || r.uncertain || r.partial) && <small>Expected: {r.correct_answer}</small>}</div>
        <span>
          <span className={`badge-pill ${r.is_correct ? 'badge-low' : 'badge-high'}`}>{r.is_correct ? 'Correct' : 'Incorrect'}</span>
          {r.partial && <small style={{ display: 'block' }}>Partly correct: an important part is missing.</small>}
          {r.method === 'ai' && <small style={{ display: 'block' }}>Checked for meaning, not just matching words.</small>}
          {r.uncertain && <small style={{ display: 'block' }}>Marked approximately: compare with the expected answer.</small>}
        </span>
      </div>)}</div>
      <button className="btn btn-primary" style={{ marginTop: 12 }} onClick={() => setResult(null)}>Back</button>
    </div>
  }

  if (attempt) {
    return <div className="card">
      <div className="card-header" style={{ position: 'sticky', top: 0, background: 'var(--surface, #fff)', zIndex: 2 }}>
        <h3>Mock exam</h3>
        <strong aria-live="polite" style={{ color: remaining < 60 ? 'var(--danger, #c0392b)' : undefined }}>Time left {fmt(remaining)}</strong>
      </div>
      <div className="stack">{attempt.questions.map((q, i) => <div key={q.id} className="form-group">
        <label><strong>{i + 1}.</strong> {q.text}</label>
        {q.options ? q.options.map((o, k) => <label key={k} style={{ display: 'block' }}>
          <input type="radio" name={`q${q.id}`} checked={answers[q.id] === String(o)} onChange={() => setAnswer(q.id, String(o))} onBlur={save} /> {o}
        </label>) : <textarea rows={3} value={answers[q.id] || ''} onChange={(e) => setAnswer(q.id, e.target.value)} onBlur={save} />}
      </div>)}</div>
      <button className="btn btn-primary" onClick={submit}>Submit exam</button>
    </div>
  }

  return <div>
    <div className="card">
      <h3>New mock exam for {unit.unit_name}</h3>
      <div className="form-group"><label htmlFor="examlab-1">Style</label>
        <select id="examlab-1" value={form.mode} onChange={(e) => setForm({ ...form, mode: e.target.value })}>{MODES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
        <small>{MODES.find((m) => m[0] === form.mode)[2]}</small></div>
      <div className="form-group"><label htmlFor="examlab-b1">Questions</label><input id="examlab-b1" type="number" min="1" max="100" value={form.count} onChange={(e) => setForm({ ...form, count: e.target.value })} /></div>
      <div className="form-group"><label htmlFor="examlab-b2">Time limit (minutes)</label><input id="examlab-b2" type="number" min="5" max="300" value={form.duration_minutes} onChange={(e) => setForm({ ...form, duration_minutes: e.target.value })} /></div>
      <button className="btn btn-primary" disabled={busy} onClick={create}>{busy ? 'Building…' : 'Start exam'}</button>
    </div>
    <div className="card" style={{ marginTop: 16 }}>
      <h3>Previous exams</h3>
      {exams.length === 0 ? <EmptyState message="No mock exams for this unit yet." /> : <table><thead><tr><th>When</th><th>Style</th><th>Questions</th><th>Best score</th><th /></tr></thead>
        <tbody>{exams.map((e) => <tr key={e.id}><td>{parseServerTime(e.created_at).toLocaleString()}</td><td>{e.mode}</td><td>{e.question_count}</td>
          <td>{e.best_score != null ? `${e.best_score}%` : '—'}</td>
          <td>{e.status !== 'completed' && <button className="btn btn-outline btn-sm" onClick={() => resume(e.id)}>Resume</button>}</td></tr>)}</tbody></table>}
    </div>
  </div>
}

function Readiness({ unit }) {
  const { showToast } = useToast()
  const [base, setBase] = useState(null)
  const [minutes, setMinutes] = useState(120)
  const [target, setTarget] = useState(70)
  const [proj, setProj] = useState(null)
  useEffect(() => {
    client.get(`/v13/readiness/${unit.id}`).then((r) => setBase(r.data)).catch((e) => showToast(extractErrorMessage(e), 'error'))
  }, [unit.id, showToast])
  useEffect(() => {
    const t = setTimeout(() => {
      client.get(`/v13/readiness/${unit.id}/what-if`, { params: { extra_minutes: minutes, target_score: target } })
        .then((r) => setProj(r.data)).catch(() => {})
    }, 400)                                               // wait until the slider settles
    return () => clearTimeout(t)
  }, [unit.id, minutes, target])
  if (!base) return <Spinner />
  return <div>
    <div className="card">
      <h3>Readiness for {unit.unit_name}: {Math.round(base.readiness_score)}%</h3>
      <ProgressBar value={base.readiness_score} />
      <HonestyNote interpretation={base.interpretation} calibration={base.calibration} />
      {base.evidence?.range && <p className="card-subtitle">Likely range: {Math.round(base.evidence.range.low)}% to {Math.round(base.evidence.range.high)}%. The range narrows as you take more quizzes.</p>}
      <p>Based on how much evidence exists: {Math.round(base.confidence * 100)}% confidence.</p>
      {base.limitations?.map((l, i) => <p key={i} className="card-subtitle">{l}</p>)}
      {base.gaps?.length > 0 && <p><strong>Needs attention:</strong> {base.gaps.join(', ')}</p>}
    </div>
    <div className="card" style={{ marginTop: 16 }}>
      <h3>What if I study more?</h3>
      <div className="form-group"><label htmlFor="examlab-extra-minutes">Extra study time: {minutes} minutes ({(minutes / 60).toFixed(1)} h)</label>
        <input id="examlab-extra-minutes" type="range" min="0" max="1200" step="30" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} style={{ width: '100%' }} /></div>
      <div className="form-group"><label htmlFor="examlab-target">Target readiness: {target}%</label>
        <input id="examlab-target" type="range" min="10" max="100" step="5" value={target} onChange={(e) => setTarget(Number(e.target.value))} style={{ width: '100%' }} /></div>
      {proj && <>
        <p><strong>{proj.baseline}% → {proj.projected}%</strong> estimated readiness after {minutes} extra minutes.</p>
        {proj.range && <p>Realistic range: <strong>{proj.range.low}%</strong> if learning is slower than usual, up to <strong>{proj.range.high}%</strong> if you complete every session.</p>}
        {proj.no_study_forecast != null && proj.days_to_exam != null && <p className="card-subtitle">If you study nothing more, forgetting is expected to bring readiness to about {proj.no_study_forecast}% by exam day ({proj.days_to_exam} days).</p>}
        {proj.learning_rate && <p className="card-subtitle">{proj.learning_rate.personalised ? `Using your own learning speed, measured from ${proj.learning_rate.observations} quiz-to-quiz interval(s)` : 'Using a typical learning speed until you have studied and re-tested'}, and assuming you complete about {Math.round((proj.completion_rate ?? 0.8) * 100)}% of planned sessions.</p>}
        <p>{proj.minutes_needed_for_target === 0 ? 'You are already at or above your target.'
          : proj.minutes_needed_for_target == null ? 'This target cannot be reached by study time alone at your current learning rate (checked up to 100 hours).'
          : `About ${proj.minutes_needed_for_target} minutes (${(proj.minutes_needed_for_target / 60).toFixed(1)} h) to reach ${target}%.`}</p>
        <table><thead><tr><th>Topic</th><th>Now</th><th>Projected</th></tr></thead>
          <tbody>{proj.per_topic.map((t) => <tr key={t.topic_id}><td>{t.topic_name}</td><td>{t.mastery}%</td><td>{t.projected}%</td></tr>)}</tbody></table>
        <details><summary>How this estimate works</summary>
          <p><em>{proj.model}</em></p>
          {[...proj.assumptions, ...proj.limitations].map((a, i) => <p key={i} className="card-subtitle">{a}</p>)}
        </details>
      </>}
    </div>
  </div>
}

function Pattern({ unit }) {
  const { showToast } = useToast()
  const [bp, setBp] = useState(null)
  const [gaps, setGaps] = useState([])
  const load = useCallback(() => {
    Promise.all([client.get(`/v13/exam-blueprint/${unit.id}`), client.get(`/v13/curriculum-gaps/${unit.id}`)])
      .then(([b, g]) => { setBp(b.data); setGaps(g.data.gaps || []) })
      .catch((e) => showToast(extractErrorMessage(e), 'error'))
  }, [unit.id, showToast])
  useEffect(() => { load() }, [load])
  const rebuild = async () => {
    try { await client.post(`/v13/exam-blueprint/${unit.id}/build`); load(); showToast('Exam pattern refreshed.', 'success') }
    catch (e) { showToast(extractErrorMessage(e), 'error') }
  }
  if (!bp) return <Spinner />
  const dist = bp.inferred_patterns?.question_type_distribution || {}
  return <div>
    <div className="card">
      <div className="card-header"><h3>Exam pattern evidence</h3><button className="btn btn-outline btn-sm" onClick={rebuild}>Refresh</button></div>
      <p>Confidence in this pattern: <strong>{Math.round(bp.confidence * 100)}%</strong>
        {' '}({bp.observed_evidence?.authentic_question_count ?? 0} past-paper questions out of {bp.observed_evidence?.question_count ?? 0})</p>
      {bp.limitations?.map((l, i) => <p key={i} className="card-subtitle">{l}</p>)}
      {Object.keys(dist).length > 0 && <table><thead><tr><th>Question type</th><th>Count</th></tr></thead>
        <tbody>{Object.entries(dist).map(([k, v]) => <tr key={k}><td>{k.replaceAll('_', ' ')}</td><td>{v}</td></tr>)}</tbody></table>}
    </div>
    <div className="card" style={{ marginTop: 16 }}>
      <h3>Gaps in your material</h3>
      {gaps.length === 0 ? <EmptyState message="No gaps found." /> : <div className="stack">{gaps.map((g, i) => <div className="list-row" key={i}>
        <div><strong>{g.gap_type.replaceAll('_', ' ')}</strong><small>{g.description}</small></div>
        <span className="badge-pill badge-medium">{Math.round(g.severity * 100)}%</span></div>)}</div>}
    </div>
  </div>
}


const OBJ_STATUS = [['UNVERIFIED', 'Not started'], ['IN_PROGRESS', 'In progress'], ['ACHIEVED', 'Achieved'], ['DROPPED', 'Dropped']]

function Objectives({ unit }) {
  const { showToast } = useToast()
  const [items, setItems] = useState(null)
  const [title, setTitle] = useState('')
  const load = useCallback(() => {
    client.get(`/v13/objectives/${unit.id}`).then((r) => setItems(r.data.objectives || [])).catch(() => setItems([]))
  }, [unit.id])
  useEffect(() => { load() }, [load])
  const add = async () => {
    if (!title.trim()) return
    try { await client.post(`/v13/objectives/${unit.id}`, { title: title.trim() }); setTitle(''); load() }
    catch (e) { showToast(extractErrorMessage(e), 'error') }
  }
  const setStatus = async (o, status) => {
    try { await client.patch(`/v13/objectives/item/${o.id}`, { status }); load() } catch (e) { showToast(extractErrorMessage(e), 'error') }
  }
  const remove = async (o) => {
    if (!window.confirm(`Delete "${o.title}"?`)) return
    try { await client.delete(`/v13/objectives/item/${o.id}`); load() } catch (e) { showToast(extractErrorMessage(e), 'error') }
  }
  if (items === null) return <Spinner />
  const done = items.filter((o) => o.status === 'ACHIEVED').length
  return <div className="card">
    <h3>Learning objectives for {unit.unit_name}</h3>
    <p className="card-subtitle">Write what you need to be able to do by the exam, then track it. {items.length > 0 && `${done} of ${items.length} achieved.`}</p>
    <div className="flex-gap">
      <input aria-label="New objective" placeholder="e.g. Solve quadratic equations by factorising" maxLength={220} value={title}
        onChange={(e) => setTitle(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') add() }} style={{ flex: 1 }} />
      <button className="btn btn-primary" onClick={add} disabled={!title.trim()}>Add</button>
    </div>
    {items.length === 0 ? <EmptyState message="No objectives yet." /> : <div className="stack" style={{ marginTop: 12 }}>{items.map((o) => <div className="list-row" key={o.id}>
      <div><strong style={{ textDecoration: o.status === 'DROPPED' ? 'line-through' : 'none' }}>{o.title}</strong>{o.description && <small>{o.description}</small>}</div>
      <div className="flex-gap">
        <select aria-label={`Status of ${o.title}`} value={o.status} onChange={(e) => setStatus(o, e.target.value)}>{OBJ_STATUS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
        <button className="btn btn-outline btn-sm" onClick={() => remove(o)}>Delete</button>
      </div>
    </div>)}</div>}
  </div>
}

function ConceptMap({ unit }) {
  const [graph, setGraph] = useState(null)
  useEffect(() => { client.get('/v13/knowledge-graph').then((r) => setGraph(r.data)).catch(() => setGraph({ nodes: [], edges: [], limitations: [] })) }, [])
  if (!graph) return <Spinner />
  const topics = graph.nodes.filter((n) => n.type === 'topic')
  const concepts = graph.nodes.filter((n) => n.type === 'concept')
  const label = Object.fromEntries(graph.nodes.map((n) => [n.id, n.label]))
  const topicIds = new Set(topics.map((t) => t.topic_id))
  const shown = topics.filter((t) => topicIds.has(t.topic_id))
  return <div>
    {graph.limitations?.map((l, i) => <div key={i} className="card"><p className="card-subtitle">{l}</p></div>)}
    {(graph.study_hints || []).length > 0 && <div className="card" style={{ marginBottom: 12 }}><h3>Use what you know</h3>{graph.study_hints.map((h, i) => <p key={i}>{h.text}</p>)}</div>}
    {shown.length === 0 ? <EmptyState message="No topics yet." /> : shown.map((t) => {
      const mine = concepts.filter((c) => c.topic_id === t.topic_id)
      const ids = new Set(mine.map((c) => c.id))
      const rel = graph.edges.filter((e) => ids.has(e.from) || ids.has(e.to))
      return <div className="card" key={t.id} style={{ marginBottom: 12 }}>
        <div className="card-header"><h3>{t.label}</h3><span>{Math.round(t.mastery)}% mastered</span></div>
        <ProgressBar value={t.mastery} />
        {mine.length === 0 ? <p className="card-subtitle">No concepts extracted from this topic's material yet.</p> :
          <p style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>{mine.sort((a, b) => b.importance - a.importance).map((c) =>
            <span key={c.id} className="badge-pill badge-medium" title={`Importance ${Math.round(c.importance * 100)}%`}>{c.label}</span>)}</p>}
        {rel.length > 0 && <details><summary>{rel.length} relationship(s)</summary>{rel.map((e, i) =>
          <p key={i} className="card-subtitle">{label[e.from]} <em>{String(e.relation).replaceAll('_', ' ')}</em> {label[e.to]}{e.relation === 'related_across_units' ? ` (another unit; shared ideas: ${(e.shared_terms || []).slice(0, 4).join(', ')}; ${Math.round((e.confidence || 0) * 100)}% similar)` : ''}</p>)}</details>}
      </div>
    })}
  </div>
}

export default function ExamLab() {
  const [params, setParams] = useSearchParams()
  const [units, setUnits] = useState([])
  const [loading, setLoading] = useState(true)
  const [tab, setTab] = useState('exam')
  const unitId = Number(params.get('unit')) || null

  useEffect(() => {
    client.get('/semesters').then(async (r) => {
      const lists = await Promise.all((r.data.semesters || []).map((s) => client.get(`/semesters/${s.id}/units`)))
      setUnits(lists.flatMap((x) => x.data.units || []))
    }).catch(() => {}).finally(() => setLoading(false))
  }, [])

  const unit = units.find((u) => u.id === unitId) || units[0]
  if (loading) return <><PageHeader title="Exam Lab" /><div className="page-body"><Spinner /></div></>
  if (!unit) return <><PageHeader title="Exam Lab" /><div className="page-body"><EmptyState message="Add a semester and unit first." /></div></>

  return <>
    <PageHeader title="Exam Lab" />
    <div className="page-body">
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="form-group"><label htmlFor="unit-pick">Unit</label>
          <select id="unit-pick" value={unit.id} onChange={(e) => setParams({ unit: e.target.value })}>{units.map((u) => <option key={u.id} value={u.id}>{u.unit_name}</option>)}</select></div>
        <div className="flex-gap" role="tablist">{[['exam', 'Mock exam'], ['ready', 'Readiness'], ['pattern', 'Exam pattern'], ['papers', 'Past papers'], ['goals', 'Objectives'], ['map', 'Concept map']].map(([k, l]) =>
          <button key={k} role="tab" aria-selected={tab === k} className={`btn btn-sm ${tab === k ? 'btn-primary' : 'btn-outline'}`} onClick={() => setTab(k)}>{l}</button>)}</div>
      </div>
      {tab === 'exam' && <MockExam key={unit.id} unit={unit} />}
      {tab === 'ready' && <Readiness key={unit.id} unit={unit} />}
      {tab === 'pattern' && <Pattern key={unit.id} unit={unit} />}
      {tab === 'papers' && <PastPapers key={unit.id} unit={unit} />}
      {tab === 'goals' && <Objectives key={unit.id} unit={unit} />}
      {tab === 'map' && <ConceptMap key={unit.id} unit={unit} />}
    </div>
  </>
}
