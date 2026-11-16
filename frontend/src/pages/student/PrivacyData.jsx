import React, { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import client from '../../api/client'
import { PageHeader, Spinner } from '../../components/UI'
import { useAuth } from '../../context/AuthContext'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

export default function PrivacyData() {
  const { showToast } = useToast()
  const { logout, refreshUser } = useAuth()
  const navigate = useNavigate()
  const [priv, setPriv] = useState(null)
  const [pilot, setPilot] = useState(null)
  const [results, setResults] = useState([])
  const [units, setUnits] = useState([])
  const [form, setForm] = useState({ unit_id: '', score_percent: '', sat_on: '' })
  const [erase, setErase] = useState({ password: '', confirm: '' })
  const [busy, setBusy] = useState(false)
  const [survey, setSurvey] = useState({ useful: 0, clear_plan: 0, trust_predictions: 0, easy_to_use: 0, would_recommend: 0, comment: '' })
  const [surveySaved, setSurveySaved] = useState(false)

  const load = useCallback(async () => {
    try {
      const [p, s, r, sem] = await Promise.all([client.get('/privacy'), client.get('/pilot/status'), client.get('/pilot/exam-results'), client.get('/semesters')])
      try { const sv = await client.get('/pilot/survey'); if (sv.data?.survey) { setSurvey({ comment: '', ...sv.data.survey }); setSurveySaved(true) } } catch { /* survey is optional */ }
      setPriv(p.data); setPilot(s.data); setResults(Array.isArray(r.data.results) ? r.data.results : [])
      const lists = await Promise.all((Array.isArray(sem.data.semesters) ? sem.data.semesters : []).map((x) => client.get(`/semesters/${x.id}/units`)))
      setUnits(lists.flatMap((x) => (Array.isArray(x.data.units) ? x.data.units : [])))
    } catch (e) { showToast(extractErrorMessage(e), 'error') }
  }, [showToast])
  useEffect(() => { load() }, [load])

  const toggleAi = async () => {
    try { await client.put('/privacy/ai', { opt_out: !priv.ai_processing_opt_out }); await load(); refreshUser?.() }
    catch (e) { showToast(extractErrorMessage(e), 'error') }
  }
  const toggleConsent = async () => {
    try { await client.put('/pilot/consent', { consent: !pilot.participating }); await load() }
    catch (e) { showToast(extractErrorMessage(e), 'error') }
  }
  const saveResult = async (e) => {
    e.preventDefault()
    try {
      await client.post('/pilot/exam-results', { unit_id: Number(form.unit_id), score_percent: Number(form.score_percent), ...(form.sat_on ? { sat_on: form.sat_on } : {}) })
      showToast('Exam result saved.', 'success'); setForm({ unit_id: '', score_percent: '', sat_on: '' }); load()
    } catch (err) { showToast(extractErrorMessage(err), 'error') }
  }
  const saveSurvey = async (e) => {
    e.preventDefault()
    try { await client.put('/pilot/survey', survey); setSurveySaved(true); showToast('Thank you. Your answers were saved.', 'success') }
    catch (err) { showToast(extractErrorMessage(err), 'error') }
  }
  const download = async () => {
    try {
      const r = await client.get('/intelligence/export')
      const url = URL.createObjectURL(new Blob([JSON.stringify(r.data, null, 2)], { type: 'application/json' }))
      const a = document.createElement('a'); a.href = url; a.download = 'my-studypulse-data.json'; a.click(); URL.revokeObjectURL(url)
    } catch (err) { showToast(extractErrorMessage(err), 'error') }
  }
  const eraseAccount = async (e) => {
    e.preventDefault(); setBusy(true)
    try {
      await client.delete('/privacy/account', { data: erase })
      showToast('Your account has been erased.', 'success')
      try { await logout() } catch { /* session is already gone */ }
      navigate('/')
    } catch (err) { showToast(extractErrorMessage(err), 'error') } finally { setBusy(false) }
  }

  if (!priv || !pilot) return <><PageHeader title="Privacy & Data" /><div className="page-body"><Spinner /></div></>
  return <>
    <PageHeader title="Privacy & Data" actions={<Link className="btn btn-outline" to="/privacy">Read the privacy policy</Link>} />
    <div className="page-body">
      <div className="card mb-24">
        <h3 className="card-title">AI and your notes</h3>
        <p className="card-subtitle">StudyPulse calculates your mastery, readiness, risk and timetable itself. AI is an optional helper for writing and wording. When it is on, these things may be sent to the AI provider:</p>
        <div className="table-wrap"><table><thead><tr><th>Feature</th><th>What is sent</th><th>If you opt out</th></tr></thead>
          <tbody>{(priv.ai_use?.features || []).map((f) => <tr key={f.feature}><td><strong>{f.feature}</strong></td><td>{f.sends}</td><td>{f.if_opted_out}</td></tr>)}</tbody></table></div>
        <p className="card-subtitle" style={{ marginTop: 8 }}>Never sent: {(priv.ai_use?.never_sent || []).join('; ')}.</p>
        <p style={{ marginTop: 8 }}>{!priv.ai_available ? 'No AI provider is configured on this server, so nothing is being sent.' : priv.ai_processing_opt_out ? 'AI processing is OFF for your content.' : 'AI processing is ON for your content.'}</p>
        <button className={`btn ${priv.ai_processing_opt_out ? 'btn-primary' : 'btn-outline'}`} onClick={toggleAi}>{priv.ai_processing_opt_out ? 'Turn AI back on' : 'Opt out of AI processing'}</button>
        <p className="card-subtitle" style={{ marginTop: 8 }}>Content already sent to a provider cannot be recalled by StudyPulse. Opting out stops anything further being sent.</p>
      </div>

      <div className="card mb-24">
        <h3 className="card-title">Your data</h3>
        <p className="card-subtitle">Delete a single document from the study material page of its topic. Deleting a topic, unit or semester removes everything inside it.</p>
        <button className="btn btn-outline" onClick={download}>Download all my data (JSON)</button>
      </div>

      <div className="card mb-24">
        <h3 className="card-title">Learning-impact pilot</h3>
        <p className="card-subtitle">Help show whether StudyPulse improves results. Taking part is optional and never affects your access or grades.</p>
        <ul>{(pilot.consent_text || []).map((t) => <li key={t}>{t}</li>)}</ul>
        <button className={`btn ${pilot.participating ? 'btn-outline' : 'btn-primary'}`} onClick={toggleConsent}>{pilot.participating ? 'Withdraw from the pilot' : 'I agree to take part'}</button>
        <h4 style={{ marginTop: 20 }}>Record an exam result</h4>
        <p className="card-subtitle">Saving your real result lets you see how accurate StudyPulse’s prediction was for you. It is only used in the pilot dataset if you have agreed above.</p>
        <form onSubmit={saveResult} className="grid grid-3" style={{ gap: 12, alignItems: 'end' }}>
          <div className="form-group"><label htmlFor="pd-unit">Unit</label>
            <select id="pd-unit" value={form.unit_id} onChange={(e) => setForm({ ...form, unit_id: e.target.value })} required><option value="">Choose a unit</option>{units.map((u) => <option key={u.id} value={u.id}>{u.unit_name}</option>)}</select></div>
          <div className="form-group"><label htmlFor="pd-score">Exam score (%)</label>
            <input id="pd-score" type="number" min="0" max="100" step="0.1" value={form.score_percent} onChange={(e) => setForm({ ...form, score_percent: e.target.value })} required /></div>
          <div className="form-group"><label htmlFor="pd-date">Date sat (optional)</label>
            <input id="pd-date" type="date" value={form.sat_on} onChange={(e) => setForm({ ...form, sat_on: e.target.value })} /></div>
          <button className="btn btn-primary" type="submit">Save result</button>
        </form>
        {results.length > 0 && <div className="table-wrap" style={{ marginTop: 12 }}><table><thead><tr><th>Date</th><th>Predicted</th><th>Range</th><th>Actual</th><th>Error</th></tr></thead>
          <tbody>{results.map((r) => <tr key={r.id}><td>{r.sat_on}</td><td>{r.predicted_readiness != null ? `${Math.round(r.predicted_readiness)}%` : '–'}</td>
            <td>{r.predicted_range ? `${Math.round(r.predicted_range[0])}–${Math.round(r.predicted_range[1])}%` : '–'}{r.inside_range != null && (r.inside_range ? ' ✓' : ' ✗')}</td>
            <td>{r.score_percent}%</td><td>{r.error != null ? `${r.error > 0 ? '+' : ''}${r.error}` : '–'}</td></tr>)}</tbody></table></div>}
      </div>


      {pilot.participating && <div className="card mb-24">
        <h3 className="card-title">Short survey</h3>
        <p className="card-subtitle">Five quick questions: 1 means strongly disagree, 5 means strongly agree. You can change your answers later.</p>
        <form onSubmit={saveSurvey}>
          {[['useful', 'StudyPulse helped me study'], ['clear_plan', 'My study plan was clear'], ['trust_predictions', 'I trusted the readiness and risk figures'], ['easy_to_use', 'It was easy to use'], ['would_recommend', 'I would recommend it to a classmate']].map(([key, text]) =>
            <div className="form-group" key={key}><label htmlFor={`sv-${key}`}>{text}</label>
              <select id={`sv-${key}`} value={survey[key] || ''} onChange={(e) => { setSurvey({ ...survey, [key]: Number(e.target.value) }); setSurveySaved(false) }} required>
                <option value="">Choose 1 to 5</option>{[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}</select></div>)}
          <div className="form-group"><label htmlFor="sv-comment">Anything else? (optional)</label>
            <textarea id="sv-comment" rows={2} maxLength={500} value={survey.comment || ''} onChange={(e) => setSurvey({ ...survey, comment: e.target.value })} /></div>
          <button className="btn btn-primary" type="submit">{surveySaved ? 'Update my answers' : 'Send my answers'}</button>
        </form>
      </div>}
      <div className="card" style={{ borderColor: 'var(--danger, #dc2626)' }}>
        <h3 className="card-title">Erase my account</h3>
        <p className="card-subtitle">This permanently deletes your study data, uploaded files and account. It cannot be undone. If you ever paid, payment records are kept for accounting with your personal details removed.</p>
        <form onSubmit={eraseAccount} className="grid grid-2" style={{ gap: 12, alignItems: 'end' }}>
          <div className="form-group"><label htmlFor="pd-pw">Password</label>
            <input id="pd-pw" type="password" autoComplete="current-password" value={erase.password} onChange={(e) => setErase({ ...erase, password: e.target.value })} required /></div>
          <div className="form-group"><label htmlFor="pd-confirm">Type DELETE MY ACCOUNT</label>
            <input id="pd-confirm" value={erase.confirm} onChange={(e) => setErase({ ...erase, confirm: e.target.value })} required /></div>
          <button className="btn btn-danger" type="submit" disabled={busy || erase.confirm !== 'DELETE MY ACCOUNT' || !erase.password}>Erase my account</button>
        </form>
      </div>
    </div>
  </>
}
