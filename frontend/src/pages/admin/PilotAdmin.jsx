import React, { useCallback, useEffect, useState } from 'react'
import client from '../../api/client'
import { PageHeader, Spinner } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

function Reading({ comparison }) {
  const r = comparison?.result
  if (!r) return <p>Not enough scores yet: each group needs at least 2.</p>
  const direction = r.difference > 0 ? 'higher' : r.difference < 0 ? 'lower' : 'the same'
  return <div>
    <p>StudyPulse group (n={r.n_a}) averaged <strong>{r.mean_a}%</strong>; comparison group (n={r.n_b}) averaged <strong>{r.mean_b}%</strong>.
      The difference is <strong>{r.difference > 0 ? '+' : ''}{r.difference} points</strong> ({direction} for the StudyPulse group), with a {Math.round(r.confidence * 100)}% interval from {r.ci_low} to {r.ci_high}. Effect size (Cohen’s d): {r.cohens_d ?? '–'}.</p>
    <p className="card-subtitle">{r.ci_excludes_zero ? 'The interval does not include zero, so the groups differ by more than chance alone would usually give.' : 'The interval includes zero, so this pilot cannot tell the groups apart.'} Without random allocation this is an association, not proof that StudyPulse caused it. The figures are not adjusted for pre-test scores.</p>
  </div>
}

export default function PilotAdmin() {
  const { showToast } = useToast()
  const [people, setPeople] = useState(null)
  const [cohorts, setCohorts] = useState(['pilot', 'control'])
  const [scores, setScores] = useState(null)
  const [summary, setSummary] = useState(null)
  const [text, setText] = useState('')

  const load = useCallback(async () => {
    try {
      const [p, c, s] = await Promise.all([client.get('/pilot/admin/participants'), client.get('/pilot/admin/comparison-scores'), client.get('/pilot/admin/summary')])
      setPeople(Array.isArray(p.data.participants) ? p.data.participants : []); if (Array.isArray(p.data.cohorts)) setCohorts(p.data.cohorts)
      setScores(c.data); setSummary(s.data)
    } catch (e) { showToast(extractErrorMessage(e), 'error'); setPeople((x) => x || []) }
  }, [showToast])
  useEffect(() => { load() }, [load])

  const setCohort = async (userId, cohort) => {
    try { await client.put(`/pilot/admin/participants/${userId}/cohort`, { cohort }); load() } catch (e) { showToast(extractErrorMessage(e), 'error') }
  }
  const addScores = async (e) => {
    e.preventDefault()
    try { const r = await client.post('/pilot/admin/comparison-scores', { scores: text }); showToast(`${r.data.added} score(s) added.`, 'success'); setText(''); load() }
    catch (err) { showToast(extractErrorMessage(err), 'error') }
  }
  const clearScores = async () => {
    if (!window.confirm('Remove all comparison-group scores?')) return
    try { await client.delete('/pilot/admin/comparison-scores'); load() } catch (e) { showToast(extractErrorMessage(e), 'error') }
  }

  if (!people) return <><PageHeader title="Pilot management" /><div className="page-body"><Spinner /></div></>
  const count = scores?.count ?? 0
  return <>
    <PageHeader title="Pilot management" />
    <div className="page-body">
      <div className="card mb-24">
        <h3 className="card-title">Participants</h3>
        <p className="card-subtitle">Only students who agreed on their Privacy & Data page appear. Students cannot choose their own group. Setting “control” only changes how a student’s results are analysed; whether they can use the planner is for your organisation to arrange.</p>
        {people.length === 0 ? <p>No students have agreed to take part yet.</p> :
          <div className="table-wrap"><table><thead><tr><th>Student</th><th>Email</th><th>Group</th><th>Exam results</th><th>Status</th></tr></thead>
            <tbody>{people.map((p) => <tr key={p.user_id}><td>{p.name}</td><td>{p.email}</td>
              <td><label className="sr-only" htmlFor={`co-${p.user_id}`}>Group for {p.name}</label>
                <select id={`co-${p.user_id}`} value={p.cohort} onChange={(e) => setCohort(p.user_id, e.target.value)}>{cohorts.map((c) => <option key={c} value={c}>{c}</option>)}</select></td>
              <td>{p.exam_results}</td><td>{p.withdrawn ? 'Withdrawn (excluded)' : 'Taking part'}</td></tr>)}</tbody></table></div>}
      </div>

      <div className="card mb-24">
        <h3 className="card-title">Comparison group scores</h3>
        <p className="card-subtitle">Marks for students who do not use StudyPulse, from the lecturer. One per line: the exam percentage, optionally followed by a comma and the pre-test percentage. No names are stored.</p>
        <form onSubmit={addScores}>
          <div className="form-group"><label htmlFor="pa-scores">Scores</label>
            <textarea id="pa-scores" rows={5} value={text} onChange={(e) => setText(e.target.value)} placeholder={'62\n48, 40\n71'} /></div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button className="btn btn-primary" type="submit" disabled={!text.trim()}>Add scores</button>
            {count > 0 && <button className="btn btn-outline" type="button" onClick={clearScores}>Remove all {count} scores</button>}
          </div>
        </form>
        <p style={{ marginTop: 8 }}>{count} comparison score(s) stored.</p>
      </div>

      <div className="card">
        <h3 className="card-title">What the data says so far</h3>
        <Reading comparison={summary?.comparison} />
        {(summary?.caveats || []).length > 0 && <ul>{summary.caveats.map((c) => <li key={c}>{c}</li>)}</ul>}
      </div>
    </div>
  </>
}
