import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import client from '../../api/client'
import { PageHeader, StatCard, Spinner } from '../../components/UI'

export default function SuperAdminDashboard() {
  const [stats, setStats] = useState(null)
  const [users, setUsers] = useState([])

  useEffect(() => {
    Promise.all([client.get('/admin/analytics'), client.get('/superadmin/users')]).then(([a, u]) => {
      setStats(a.data)
      setUsers(u.data.users)
    }).catch(() => {})
  }, [])

  if (!stats) return <div className="page-body"><Spinner /></div>

  const admins = users.filter((u) => u.role === 'admin')
  const superadmins = users.filter((u) => u.role === 'superadmin')

  return (
    <>
      <PageHeader title="Super Administrator Oversight" />
      <div className="page-body">
        <div className="grid grid-4 mb-24">
          <StatCard label="Total Students" value={stats.total_students} />
          <StatCard label="Administrators" value={admins.length} />
          <StatCard label="Average Mastery" value={`${stats.average_mastery}%`} />
          <StatCard label="Quizzes Taken" value={stats.total_quizzes_taken} />
        </div>

        <div className="grid grid-2">
          <div className="card">
            <h3 className="card-title">Protected Super Administrator</h3>
            <p className="card-subtitle">This account can never be deleted, deactivated, or demoted by anyone, including itself.</p>
            {superadmins.map((s) => (
              <div key={s.id} className="flex-gap">
                <span className="badge-pill badge-medium">👑 Invincible</span>
                <strong>{s.name}</strong>
                <span className="text-sm text-slate">{s.email}</span>
              </div>
            ))}
          </div>

          <div className="card">
            <h3 className="card-title">Quick Actions</h3>
            <div className="flex-gap" style={{ flexWrap: 'wrap' }}>
              <Link className="btn btn-gold btn-sm" to="/superadmin/users">Manage Users & Admins</Link>
              <Link className="btn btn-outline btn-sm" to="/superadmin/subscriptions">Manage Subscriptions</Link><Link className="btn btn-outline btn-sm" to="/superadmin/audit-log">View Audit Log</Link>
              <Link className="btn btn-outline btn-sm" to="/admin/content">Content Moderation</Link>
            </div>
          </div>
        </div>
      </div>
    </>
  )
}
