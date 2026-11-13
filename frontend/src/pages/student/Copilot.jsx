import React, { useEffect, useRef, useState } from 'react'
import client from '../../api/client'
import { PageHeader } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

const MODES = [['tutor', 'Explain'], ['quiz', 'Quiz me'], ['summarise', 'Summarise'], ['revise', 'Revision notes']]

export default function Copilot() {
  const { showToast } = useToast()
  const [topics, setTopics] = useState([])
  const [topicId, setTopicId] = useState('')
  const [mode, setMode] = useState('tutor')
  const [question, setQuestion] = useState('')
  const [thread, setThread] = useState([])
  const [busy, setBusy] = useState(false)
  const end = useRef(null)

  useEffect(() => {
    client.get('/semesters').then(async (r) => {
      const units = (await Promise.all((r.data.semesters || []).map((s) => client.get(`/semesters/${s.id}/units`)))).flatMap((x) => x.data.units || [])
      const lists = await Promise.all(units.map((u) => client.get(`/units/${u.id}/topics`).then((t) => (t.data.topics || []).map((x) => ({ ...x, unit_name: u.unit_name })))))
      setTopics(lists.flat())
    }).catch(() => {})
  }, [])
  useEffect(() => { end.current?.scrollIntoView?.({ behavior: 'smooth' }) }, [thread])

  const ask = async () => {
    const q = question.trim()
    if (!q || busy) return
    setBusy(true); setQuestion('')
    setThread((t) => [...t, { role: 'me', text: q }])
    try {
      const r = await client.post('/v13/copilot', { question: q, mode, ...(topicId ? { topic_id: Number(topicId) } : {}) })
      setThread((t) => [...t, { role: 'ai', ...r.data }])
    } catch (e) {
      setThread((t) => [...t, { role: 'ai', response: extractErrorMessage(e), grounded: false, confidence: 0, error: true }])
      showToast(extractErrorMessage(e), 'error')
    } finally { setBusy(false) }
  }

  return <>
    <PageHeader title="Study Copilot" />
    <div className="page-body">
      <div className="card" style={{ marginBottom: 16 }}>
        <p className="card-subtitle">Answers come only from material you uploaded. If your notes do not cover a question, the copilot says so instead of guessing.</p>
        <div className="flex-gap">
          <select aria-label="Limit to topic" value={topicId} onChange={(e) => setTopicId(e.target.value)}>
            <option value="">All my material</option>{topics.map((t) => <option key={t.id} value={t.id}>{t.unit_name} · {t.topic_name}</option>)}</select>
          <select aria-label="Mode" value={mode} onChange={(e) => setMode(e.target.value)}>{MODES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
        </div>
      </div>
      <div className="stack" aria-live="polite">{thread.map((m, i) => m.role === 'me'
        ? <div key={i} className="card" style={{ marginLeft: 'auto', maxWidth: '80%' }}>{m.text}</div>
        : <div key={i} className="card" style={{ maxWidth: '90%' }}>
          <div style={{ whiteSpace: 'pre-wrap' }}>{m.response}</div>
          {!m.error && <small style={{ display: 'block', marginTop: 8 }}>
            {m.grounded ? `Grounded in ${m.source_fragment_ids?.length || 0} passage(s) of your notes` : 'Not grounded in your notes'}
            {m.confidence > 0 && ` · match confidence ${Math.round(m.confidence * 100)}%`}
            {m.search && ` · searched by ${m.search}`}
          </small>}
          {m.limitations?.map((l, k) => <small key={k} style={{ display: 'block' }}>{l}</small>)}
        </div>)}<div ref={end} /></div>
      <div className="card" style={{ marginTop: 16 }}>
        <label htmlFor="copilot-q">Your question</label>
        <textarea id="copilot-q" rows={3} maxLength={6000} value={question} onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) ask() }} />
        <button className="btn btn-primary" disabled={busy || !question.trim()} onClick={ask}>{busy ? 'Thinking…' : 'Ask'}</button>
      </div>
    </div>
  </>
}
