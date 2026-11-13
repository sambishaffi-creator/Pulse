import React, { useEffect, useState } from 'react'
import client from '../../api/client'
import { PageHeader, StatCard, Spinner } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

export default function AdminDashboard() {
  const { showToast } = useToast()
  const [stats, setStats] = useState(null)
  const [threshold, setThreshold] = useState(70)
  const [saving, setSaving] = useState(false)

  const load = () => {
    Promise.all([client.get('/admin/analytics'), client.get('/admin/settings')]).then(([a, s]) => {
      setStats(a.data)
      setThreshold(s.data.mastery_threshold)
    }).catch(() => {})
  }
  useEffect(()=>{load()},[])

  const handleSaveThreshold = async () => {
    setSaving(true)
    try {
      await client.put('/admin/settings/mastery-threshold', { value: Number(threshold) })
      showToast('Mastery threshold updated system-wide.', 'success')
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    } finally {
      setSaving(false)
    }
  }

  if (!stats) return <div className="page-body"><Spinner /></div>

  return (
    <>
      <PageHeader title="Administration Dashboard" />
      <div className="page-body">
        <div className="grid grid-4 mb-24">
          <StatCard label="Total Students" value={stats.total_students} />
          <StatCard label="Active Students" value={stats.active_students} />
          <StatCard label="Average Mastery" value={`${stats.average_mastery}%`} />
          <StatCard label="Quizzes Taken" value={stats.total_quizzes_taken} />
        </div>

        <div className="card" style={{ maxWidth: 420 }}>
          <h3 className="card-title">Global Mastery Threshold</h3>
          <p className="card-subtitle">Topics scoring below this value are treated as "weak" by the adaptive scheduler for every student.</p>
          <div className="field">
            <input type="number" min="0" max="100" value={threshold} onChange={(e) => setThreshold(e.target.value)} />
          </div>
          <button className="btn btn-gold" onClick={handleSaveThreshold} disabled={saving}>{saving ? 'Saving...' : 'Save Threshold'}</button>
        </div>
      </div>
    </>
  )
}
