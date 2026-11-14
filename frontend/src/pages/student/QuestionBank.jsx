import React, { useCallback, useEffect, useState } from 'react'
import client from '../../api/client'
import { EmptyState, PageHeader, Spinner } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

// A rubric criterion is edited as plain text. Keywords are separated by commas; inside one keyword,
// "|" lists alternatives (so "redundancy | duplication" is met by either word).
const groupToText = (g) => (Array.isArray(g) ? g.join(' | ') : String(g))
const toForm = (rubric) => (Array.isArray(rubric) ? rubric : []).map((c) => ({
  id: c.id || '', weight: String(c.weight ?? 1), keywords: (c.keywords || []).map(groupToText).join(', '),
  required: (c.required_any || []).join(', '), feedback: c.feedback || '',
}))
const toRubric = (rows) => rows.map((r, i) => ({
  id: (r.id || `c${i + 1}`).trim(), weight: Number(r.weight) || 0,
  keywords: r.keywords.split(',').map((k) => k.trim()).filter(Boolean).map((k) => { const opts = k.split('|').map((o) => o.trim()).filter(Boolean); return opts.length > 1 ? opts : opts[0] }),
  required_any: r.required.split(',').map((k) => k.trim()).filter(Boolean), feedback: r.feedback.trim(),
}))

function QuestionEditor({ question, onSaved }) {
  const { showToast } = useToast()
  const [open, setOpen] = useState(false)
  const [alts, setAlts] = useState((question.alternative_answers || []).join('\n'))
  const [rows, setRows] = useState(toForm(question.rubric))
  const [tryText, setTryText] = useState('')
  const [preview, setPreview] = useState(null)
  const altList = () => alts.split('\n').map((a) => a.trim()).filter(Boolean)
  const update = (i, key, value) => setRows(rows.map((r, j) => (j === i ? { ...r, [key]: value } : r)))

  const saveAlts = async () => {
    try { await client.put(`/quiz/questions/${question.id}/alternatives`, { alternatives: altList() }); showToast('Accepted answers saved.', 'success'); onSaved?.() }
    catch (e) { showToast(extractErrorMessage(e), 'error') }
  }
  const saveRubric = async () => {
    try {
      await client.put(`/quiz/questions/${question.id}/rubric`, { rubric: rows.length ? toRubric(rows) : null })
      showToast(rows.length ? 'Marking rubric saved.' : 'Marking rubric removed.', 'success'); onSaved?.()
    } catch (e) { showToast(extractErrorMessage(e), 'error') }
  }
  const tryAnswer = async () => {
    try {
      const r = await client.post(`/quiz/questions/${question.id}/grade-preview`, { answer: tryText, alternatives: altList(), rubric: rows.length ? toRubric(rows) : null })
      setPreview(r.data.result)
    } catch (e) { showToast(extractErrorMessage(e), 'error') }
  }

  return <div className="card mb-24">
    <p><strong>{question.question_text}</strong></p>
    <p className="card-subtitle">Model answer: {question.correct_answer}</p>
    <button type="button" className="btn btn-outline btn-sm" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Close' : 'Edit accepted answers and marking'}</button>
    {open && <div className="qb-grid" style={{ marginTop: 12 }}>
      <div className="form-group">
        <label htmlFor={`alts-${question.id}`}>Other correct answers (one per line, up to 5)</label>
        <textarea id={`alts-${question.id}`} rows={3} value={alts} onChange={(e) => setAlts(e.target.value)} placeholder="A differently worded answer that is also right" />
        <button type="button" className="btn btn-primary btn-sm" onClick={saveAlts}>Save accepted answers</button>
      </div>

      <div>
        <h4>Marking rubric for long answers</h4>
        <p className="card-subtitle">Each criterion has a weight and keywords. Use “|” inside a keyword for alternatives, for example <code>redundancy | duplication</code>. A required term must appear or the criterion scores at most 25%.</p>
        {rows.map((r, i) => <div key={i} className="qb-criterion">
          <div className="grid grid-2">
            <div className="form-group"><label htmlFor={`k-${question.id}-${i}`}>Keywords for criterion {i + 1}</label>
              <input id={`k-${question.id}-${i}`} value={r.keywords} onChange={(e) => update(i, 'keywords', e.target.value)} placeholder="redundancy | duplication, tables" /></div>
            <div className="form-group"><label htmlFor={`w-${question.id}-${i}`}>Weight</label>
              <input id={`w-${question.id}-${i}`} type="number" min="0.1" step="0.1" value={r.weight} onChange={(e) => update(i, 'weight', e.target.value)} /></div>
            <div className="form-group"><label htmlFor={`r-${question.id}-${i}`}>Required terms (optional)</label>
              <input id={`r-${question.id}-${i}`} value={r.required} onChange={(e) => update(i, 'required', e.target.value)} /></div>
            <div className="form-group"><label htmlFor={`f-${question.id}-${i}`}>Hint shown if missed</label>
              <input id={`f-${question.id}-${i}`} value={r.feedback} onChange={(e) => update(i, 'feedback', e.target.value)} /></div>
          </div>
          <button type="button" className="btn btn-outline btn-sm" onClick={() => setRows(rows.filter((_, j) => j !== i))}>Remove criterion {i + 1}</button>
        </div>)}
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {rows.length < 8 && <button type="button" className="btn btn-outline btn-sm" onClick={() => setRows([...rows, { id: '', weight: '1', keywords: '', required: '', feedback: '' }])}>Add criterion</button>}
          <button type="button" className="btn btn-primary btn-sm" onClick={saveRubric}>{rows.length ? 'Save rubric' : 'Remove rubric'}</button>
        </div>
      </div>

      <div>
        <h4>Try an answer</h4>
        <p className="card-subtitle">Tests the unsaved accepted answers and rubric above. Nothing is recorded or counted in your results.</p>
        <label htmlFor={`try-${question.id}`} className="sr-only">Sample answer</label>
        <textarea id={`try-${question.id}`} rows={3} value={tryText} onChange={(e) => setTryText(e.target.value)} placeholder="Type an answer a student might give" />
        <button type="button" className="btn btn-outline btn-sm" onClick={tryAnswer} disabled={!tryText.trim()}>Mark this answer</button>
        {preview && <div className="qb-result" role="status">
          <p><strong>{Math.round((preview.confidence || 0) * 100)}%</strong> · {preview.is_correct ? 'counts as correct' : 'does not count as correct'}{preview.matched_reference > 0 ? ' (matched an accepted answer)' : ''}</p>
          {(preview.criteria || []).map((c) => <p key={c.id} className={c.met ? 'qb-met' : 'qb-missed'}>{c.met ? '✓' : '✗'} {c.id}: {Math.round(c.score * 100)}%{!c.met && c.feedback ? ` – ${c.feedback}` : ''}</p>)}
          {preview.signals?.negation_capped && <p className="card-subtitle">Capped because the answer contains more negation than the model answer; keyword marking cannot tell if a claim is backwards.</p>}
          {preview.human_review_recommended && <p className="card-subtitle">Keyword marking is evidence, not understanding. Rubric marks are flagged for review.</p>}
        </div>}
      </div>
    </div>}
  </div>
}

export default function QuestionBank() {
  const { showToast } = useToast()
  const [units, setUnits] = useState([])
  const [topics, setTopics] = useState([])
  const [unitId, setUnitId] = useState('')
  const [topicId, setTopicId] = useState('')
  const [data, setData] = useState(null)
  const [page, setPage] = useState(1)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    client.get('/semesters').then(async (r) => {
      const sems = Array.isArray(r.data.semesters) ? r.data.semesters : []
      const lists = await Promise.all(sems.map((s) => client.get(`/semesters/${s.id}/units`)))
      setUnits(lists.flatMap((x) => (Array.isArray(x.data.units) ? x.data.units : [])))
    }).catch((e) => showToast(extractErrorMessage(e), 'error')).finally(() => setLoading(false))
  }, [showToast])

  useEffect(() => {
    setTopics([]); setTopicId(''); setData(null)
    if (!unitId) return
    client.get(`/units/${unitId}/topics`).then((r) => setTopics(Array.isArray(r.data.topics) ? r.data.topics : []))
      .catch((e) => showToast(extractErrorMessage(e), 'error'))
  }, [unitId, showToast])

  const loadQuestions = useCallback(() => {
    if (!topicId) return
    client.get(`/quiz/topics/${topicId}/questions`, { params: { page, page_size: 20 } }).then((r) => setData(r.data))
      .catch((e) => showToast(extractErrorMessage(e), 'error'))
  }, [topicId, page, showToast])
  useEffect(() => { setPage(1) }, [topicId])
  useEffect(() => { loadQuestions() }, [loadQuestions])

  if (loading) return <><PageHeader title="Question Bank" /><div className="page-body"><Spinner /></div></>
  const questions = Array.isArray(data?.questions) ? data.questions : []
  const pages = Math.max(1, Math.ceil((data?.total || 0) / 20))
  return <>
    <PageHeader title="Question Bank" />
    <div className="page-body">
      <p className="card-subtitle">Questions are made from your notes. Two different answers can both be right, and a long answer can have several required ideas. Here you can tell StudyPulse how to mark them fairly.</p>
      <div className="card mb-24 grid grid-2" style={{ gap: 12 }}>
        <div className="form-group"><label htmlFor="qb-unit">Unit</label>
          <select id="qb-unit" value={unitId} onChange={(e) => setUnitId(e.target.value)}><option value="">Choose a unit</option>{units.map((u) => <option key={u.id} value={u.id}>{u.unit_name}</option>)}</select></div>
        <div className="form-group"><label htmlFor="qb-topic">Topic</label>
          <select id="qb-topic" value={topicId} onChange={(e) => setTopicId(e.target.value)} disabled={!topics.length}><option value="">Choose a topic</option>{topics.map((t) => <option key={t.id} value={t.id}>{t.topic_name}</option>)}</select></div>
      </div>
      {!units.length && <EmptyState message="Add a unit and upload notes first; questions are created from your notes." />}
      {topicId && data && !questions.length && <EmptyState message="This topic has no questions yet. Upload notes to create some." />}
      {questions.map((q) => <QuestionEditor key={`${q.id}-${(q.alternative_answers || []).length}-${q.rubric ? 1 : 0}`} question={q} onSaved={loadQuestions} />)}
      {pages > 1 && <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
        <button className="btn btn-outline btn-sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
        <span>Page {page} of {pages}</span>
        <button className="btn btn-outline btn-sm" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button>
      </div>}
    </div>
  </>
}
