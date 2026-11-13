import React, { useEffect, useState } from 'react'
import { parseServerTime } from '../../utils/serverTime'
import client from '../../api/client'
import { PageHeader, StatCard, Spinner, ProgressBar } from '../../components/UI'

export default function SystemHealth() {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [lastChecked, setLastChecked] = useState(null)

  const load = () => {
    client.get('/admin/system-health').then((res) => {
      setData(res.data)
      setLastChecked(new Date())
    }).catch(() => {}).finally(() => setLoading(false))
  }

  useEffect(() => {
    load()
    const interval = setInterval(load, 30000)
    return () => clearInterval(interval)
  }, [])

  if (loading && !data) return <div className="page-body"><Spinner /></div>
  if (!data) return null

  const dbOk = data.database.status === 'ok'

  return (
    <>
      <PageHeader title="System Health" actions={
        <button className="btn btn-outline btn-sm" onClick={load}>Refresh</button>
      } />
      <div className="page-body">
        <div className="grid grid-3 mb-24">
          <div className="card">
            <div className="flex-between mb-8">
              <span className="card-title" style={{ margin: 0 }}>Database</span>
              <span className={`badge-pill ${dbOk ? 'badge-low' : 'badge-high'}`}>{dbOk ? 'Healthy' : 'Error'}</span>
            </div>
            <p className="text-sm text-slate">
              {dbOk ? `Responding in ${data.database.latency_ms}ms` : data.database.error}
            </p>
          </div>
          <div className="card">
            <div className="card-title">Uptime</div>
            <div className="stat-value" style={{ fontSize: 20 }}>{data.uptime_human}</div>
            <p className="text-sm text-slate mt-8">Since the backend process last started</p>
          </div>
          <div className="card">
            <div className="card-title">Email Delivery</div>
            <span className={`badge-pill ${data.configuration.email_configured ? 'badge-low' : 'badge-medium'}`}>
              {data.configuration.email_configured ? 'Configured' : 'Demo mode'}
            </span>
            <p className="text-sm text-slate mt-8">Provider: {data.configuration.email_provider}</p>
          </div>
        </div>

        <div className="grid grid-4 mb-24">
          <StatCard label="Total Users" value={data.counts.total_users ?? '—'} />
          <StatCard label="Active Users" value={data.counts.active_users ?? '—'} />
          <StatCard label="Quiz Sessions" value={data.counts.total_quiz_sessions ?? '—'} />
          <StatCard label="PDF Uploads" value={data.counts.total_pdf_uploads ?? '—'} />
        </div>

        <div className="grid grid-2 mb-24">
          <div className="card">
            <h3 className="card-title">Storage</h3>
            <p className="text-sm text-slate mb-16">Uploads: {data.storage.uploads_folder_mb} MB · Avatars: {data.storage.avatars_folder_mb} MB</p>
            {data.storage.disk && (
              <>
                <div className="flex-between mb-8">
                  <span className="text-sm">Disk usage</span>
                  <span className="text-sm text-slate">{data.storage.disk.used_gb}GB / {data.storage.disk.total_gb}GB</span>
                </div>
                <ProgressBar value={data.storage.disk.used_percent} />
              </>
            )}
          </div>

          <div className="card">
            <h3 className="card-title">Security Configuration</h3>
            <table>
              <tbody>
                <tr><td>Geo-restriction</td><td style={{ textTransform: 'capitalize' }}>{data.configuration.geo_restriction_mode}</td></tr>
                <tr><td>VPN/proxy blocking</td><td>{data.configuration.vpn_check_enabled ? 'Enabled' : 'Disabled'}</td></tr>
                <tr><td>Rate limit storage</td><td>{data.configuration.rate_limit_storage}</td></tr>
              </tbody>
            </table>
          </div>
        </div>

        <div className="card">
          <h3 className="card-title">Recent Administrative Actions</h3>
          {data.recent_admin_actions.length === 0 ? (
            <p className="text-sm text-slate">No recent actions recorded.</p>
          ) : (
            <table>
              <thead><tr><th>When</th><th>Actor</th><th>Action</th></tr></thead>
              <tbody>
                {data.recent_admin_actions.map((a) => (
                  <tr key={a.id}>
                    <td>{parseServerTime(a.created_at).toLocaleString()}</td>
                    <td>{a.actor_email}</td>
                    <td>{a.action}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        {lastChecked && <p className="text-sm text-slate mt-16">Last checked: {lastChecked.toLocaleTimeString()} (auto-refreshes every 30s)</p>}
      </div>
    </>
  )
}
