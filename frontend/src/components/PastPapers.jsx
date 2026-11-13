import React, { useEffect, useState } from 'react'
import client from '../api/client'
import BatchUploader from './BatchUploader'
import { Spinner, EmptyState } from './UI'

const THIS_YEAR = new Date().getFullYear()
const YEARS = Array.from({ length: 15 }, (_, i) => THIS_YEAR - i)

// Exam Lab > Past papers: the student submits old exam papers (PDF, Word, or photos) for this unit. They are read with the
// same pipeline as study notes, and the questions found in them feed the exam pattern and the "past papers only" mock exam.
export default function PastPapers({ unit }) {
  const [topics, setTopics] = useState(null)
  const [topicId, setTopicId] = useState('')
  const [year, setYear] = useState('')
  const [done, setDone] = useState(0)

  useEffect(() => {
    client.get(`/units/${unit.id}/topics`)
      .then((r) => { const list = r.data.topics || []; setTopics(list); if (list[0]) setTopicId(String(list[0].id)) })
      .catch(() => setTopics([]))
  }, [unit.id])

  if (!topics) return <div className="card"><Spinner /></div>
  if (topics.length === 0) return <div className="card"><EmptyState message="Add at least one topic to this unit first (Units & Topics). Past-paper questions are filed under a topic." /></div>

  return (
    <div className="card">
      <h3 className="card-title">Submit past papers for {unit.unit_name}</h3>
      <p className="card-subtitle">Upload old exam papers as PDF, Word, or clear photos of the pages. You can send several at once. The questions in them improve your exam pattern and unlock the “authentic-only” mock exam.</p>
      <div className="grid grid-2">
        <div className="form-group"><label htmlFor="pp-topic">File the questions under</label>
          <select id="pp-topic" value={topicId} onChange={(e) => setTopicId(e.target.value)}>{topics.map((t) => <option key={t.id} value={t.id}>{t.topic_name}</option>)}</select></div>
        <div className="form-group"><label htmlFor="pp-year">Exam year (optional)</label>
          <select id="pp-year" value={year} onChange={(e) => setYear(e.target.value)}><option value="">Not sure</option>{YEARS.map((y) => <option key={y} value={y}>{y}</option>)}</select></div>
      </div>
      <BatchUploader key={`${topicId}-${year}`} topicId={topicId} kind="past_paper" examYear={year} title="Choose past papers" hint="Up to 10 files · 20MB each · photos are shrunk automatically" onUploaded={() => setDone((n) => n + 1)} />
      {done > 0 && <p className="text-sm text-slate mt-8">Processing takes a few minutes. Questions appear in your exam pattern once it finishes. These papers count as <strong>submitted by you</strong>, not independently verified, and the Exam pattern tab says so.</p>}
    </div>
  )
}
