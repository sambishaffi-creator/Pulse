import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import client from '../../api/client'
import { PageHeader, Modal, EmptyState, Spinner, DifficultyBadge, ProgressBar } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

export default function UnitsTopics() {
  const { showToast } = useToast()
  const [semesters, setSemesters] = useState([])
  const [semesterId, setSemesterId] = useState('')
  const [units, setUnits] = useState([])
  const [expanded, setExpanded] = useState(null)
  const [topicsByUnit, setTopicsByUnit] = useState({})
  const [loading, setLoading] = useState(true)

  const [showUnitModal, setShowUnitModal] = useState(false)
  const [unitForm, setUnitForm] = useState({ unit_name: '', exam_date: '', difficulty_level: 'Medium' })

  const [showTopicModal, setShowTopicModal] = useState(null) // unit_id
  const [topicName, setTopicName] = useState('')

  useEffect(() => {
    client.get('/semesters').then((res) => {
      setSemesters(res.data.semesters)
      if (res.data.semesters.length) setSemesterId(res.data.semesters[0].id)
    }).catch(() => {
      // Fall through to the empty state instead of spinning forever.
    }).finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    if (!semesterId) return
    client.get(`/semesters/${semesterId}/units`).then((res) => setUnits(res.data.units))
  }, [semesterId])

  const loadTopics = (unitId) => {
    client.get(`/units/${unitId}/topics`).then((res) => {
      setTopicsByUnit((prev) => ({ ...prev, [unitId]: res.data.topics }))
    })
  }

  const toggleExpand = (unitId) => {
    if (expanded === unitId) { setExpanded(null); return }
    setExpanded(unitId)
    if (!topicsByUnit[unitId]) loadTopics(unitId)
  }

  const reloadUnits = () => client.get(`/semesters/${semesterId}/units`).then((res) => setUnits(res.data.units))

  const handleCreateUnit = async (e) => {
    e.preventDefault()
    try {
      await client.post(`/semesters/${semesterId}/units`, unitForm)
      showToast('Unit created.', 'success')
      setShowUnitModal(false)
      setUnitForm({ unit_name: '', exam_date: '', difficulty_level: 'Medium' })
      reloadUnits()
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    }
  }

  const handleDeleteUnit = async (unitId) => {
    if (!window.confirm('Delete this unit and all its topics, notes, questions, and schedule entries?')) return
    try {
      await client.delete(`/units/${unitId}`)
      showToast('Unit deleted.', 'success')
      reloadUnits()
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    }
  }

  const handleCreateTopic = async (e) => {
    e.preventDefault()
    try {
      await client.post(`/units/${showTopicModal}/topics`, { topic_name: topicName })
      showToast('Topic added.', 'success')
      loadTopics(showTopicModal)
      reloadUnits()
      setShowTopicModal(null)
      setTopicName('')
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    }
  }

  const handleDeleteTopic = async (unitId, topicId) => {
    if (!window.confirm('Delete this topic and all its notes, questions, and quiz history?')) return
    try {
      await client.delete(`/topics/${topicId}`)
      showToast('Topic deleted.', 'success')
      loadTopics(unitId)
      reloadUnits()
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    }
  }

  if (loading) return <div className="page-body"><Spinner /></div>

  return (
    <>
      <PageHeader title="Units & Topics" actions={
        semesterId && <button className="btn btn-gold" onClick={() => setShowUnitModal(true)}>+ Add Unit</button>
      } />
      <div className="page-body">
        {semesters.length === 0 ? (
          <EmptyState message="Create a semester first before adding units." />
        ) : (
          <>
            <div className="field" style={{ maxWidth: 320 }}>
              <label htmlFor="unitstopics-1">Semester</label>
              <select id="unitstopics-1" value={semesterId} onChange={(e) => setSemesterId(e.target.value)}>
                {semesters.map((s) => <option key={s.id} value={s.id}>{s.semester_name}</option>)}
              </select>
            </div>

            {units.length === 0 ? (
              <EmptyState message="No units in this semester yet." />
            ) : (
              <div className="grid" style={{ gridTemplateColumns: '1fr', gap: 14 }}>
                {units.map((u) => (
                  <div key={u.id} className="card">
                    <div className="flex-between">
                      <div style={{ flex: 1, cursor: 'pointer' }} onClick={() => toggleExpand(u.id)}>
                        <div className="flex-gap mb-8">
                          <strong>{u.unit_name}</strong>
                          <DifficultyBadge level={u.difficulty_level} />
                        </div>
                        <div className="text-sm text-slate mb-8">Exam date: {u.exam_date} · {u.topic_count} topic(s)</div>
                        <ProgressBar value={u.progress} />
                      </div>
                      <div className="flex-gap" style={{ marginLeft: 16 }}>
                        <button className="btn btn-outline btn-sm" onClick={() => setShowTopicModal(u.id)}>+ Topic</button>
                        <button className="btn btn-outline btn-sm" onClick={() => handleDeleteUnit(u.id)}>Delete</button>
                      </div>
                    </div>

                    {expanded === u.id && (
                      <div className="mt-16" style={{ borderTop: '1px solid var(--border)', paddingTop: 14 }}>
                        {!topicsByUnit[u.id] ? <Spinner /> : topicsByUnit[u.id].length === 0 ? (
                          <p className="text-sm text-slate">No topics yet.</p>
                        ) : (
                          <table>
                            <thead><tr><th>Topic</th><th>Mastery</th><th>Questions</th><th></th></tr></thead>
                            <tbody>
                              {topicsByUnit[u.id].map((t) => (
                                <tr key={t.id}>
                                  <td>{t.topic_name}</td>
                                  <td style={{ width: 140 }}><ProgressBar value={t.mastery_score} /></td>
                                  <td>{t.question_count}</td>
                                  <td>
                                    <div className="flex-gap">
                                      <Link className="btn btn-outline btn-sm" to={`/topics/${t.id}/notes`}>Notes</Link>
                                      <Link className="btn btn-outline btn-sm" to={`/topics/${t.id}/quiz`}>Quiz</Link>
                                      <button className="btn btn-outline btn-sm" onClick={() => handleDeleteTopic(u.id, t.id)}>Delete</button>
                                    </div>
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        )}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </>
        )}
      </div>

      {showUnitModal && (
        <Modal title="Add Unit" onClose={() => setShowUnitModal(false)}>
          <form onSubmit={handleCreateUnit}>
            <div className="field">
              <label htmlFor="unitstopics-2">Unit name</label>
              <input id="unitstopics-2" required value={unitForm.unit_name} onChange={(e) => setUnitForm({ ...unitForm, unit_name: e.target.value })} placeholder="e.g. Database Management Systems" />
            </div>
            <div className="field">
              <label htmlFor="unitstopics-3">Examination date</label>
              <input id="unitstopics-3" type="date" required value={unitForm.exam_date} onChange={(e) => setUnitForm({ ...unitForm, exam_date: e.target.value })} />
            </div>
            <div className="field">
              <label htmlFor="unitstopics-4">Difficulty level</label>
              <select id="unitstopics-4" value={unitForm.difficulty_level} onChange={(e) => setUnitForm({ ...unitForm, difficulty_level: e.target.value })}>
                <option>Low</option><option>Medium</option><option>High</option>
              </select>
            </div>
            <button className="btn btn-primary btn-block">Create Unit</button>
          </form>
        </Modal>
      )}

      {showTopicModal && (
        <Modal title="Add Topic" onClose={() => setShowTopicModal(null)}>
          <form onSubmit={handleCreateTopic}>
            <div className="field">
              <label htmlFor="unitstopics-5">Topic name</label>
              <input id="unitstopics-5" required value={topicName} onChange={(e) => setTopicName(e.target.value)} placeholder="e.g. Normalisation" />
            </div>
            <button className="btn btn-primary btn-block">Add Topic</button>
          </form>
        </Modal>
      )}
    </>
  )
}
