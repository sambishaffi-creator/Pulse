import React, { useEffect, useState } from 'react'
import client from '../../api/client'
import { PageHeader, StatCard, Spinner, ProgressBar, EmptyState } from '../../components/UI'

const TABS = ['Server', 'APIs', 'Storage', 'Active Users']

export default function Monitor() {
  const [tab, setTab] = useState('Server')
  const [server, setServer] = useState(null)
  const [apis, setApis] = useState(null)
  const [storage, setStorage] = useState(null)
  const [activeUsers, setActiveUsers] = useState(null)

  const load = () => {
    client.get('/superadmin/monitor/server').then((res) => setServer(res.data)).catch(() => {})
    client.get('/superadmin/monitor/apis').then((res) => setApis(res.data)).catch(() => {})
    client.get('/superadmin/monitor/storage').then((res) => setStorage(res.data)).catch(() => {})
    client.get('/superadmin/monitor/active-users').then((res) => setActiveUsers(res.data)).catch(() => {})
  }

  useEffect(() => {
    load()
    const interval = setInterval(load, 20000)
    return () => clearInterval(interval)
  }, [])

  const formatUptime = (seconds) => {
    if (seconds == null) return '—'
    const h = Math.floor(seconds / 3600)
    const m = Math.floor((seconds % 3600) / 60)
    return `${h}h ${m}m`
  }

  return (
    <>
      <PageHeader title="System Monitor" actions={<button className="btn btn-outline btn-sm" onClick={load}>Refresh</button>} />
      <div className="page-body">
        <div className="tabs">
          {TABS.map((t) => (
            <div key={t} className={`tab ${tab === t ? 'active' : ''}`} onClick={() => setTab(t)}>{t}</div>
          ))}
        </div>

        {tab === 'Server' && (
          server ? (
            <div className="grid grid-4">
              <StatCard label="Server Uptime" value={formatUptime(server.uptime_seconds)} />
              <StatCard label="CPU Usage" value={server.cpu_percent != null ? `${server.cpu_percent}%` : '—'} />
              <StatCard label="System Memory" value={server.system_memory_percent != null ? `${server.system_memory_percent}%` : '—'}
                sub={server.system_memory_total_gb ? `of ${server.system_memory_total_gb}GB total` : ''} />
              <StatCard label="Process Memory" value={server.process_memory_mb != null ? `${server.process_memory_mb}MB` : '—'} />
              <div className="card" style={{ gridColumn: '1 / -1' }}>
                <h3 className="card-title">Database</h3>
                <p className="text-sm text-slate">
                  Status: <strong>{server.database.status}</strong>
                  {server.database.latency_ms != null && ` · Latency: ${server.database.latency_ms}ms`}
                </p>
                <p className="text-sm text-slate mt-8">Task queue mode: {server.celery_mode}</p>
                <p className="text-sm text-slate mt-8">Worker process ID: {server.worker_pid}</p>
              </div>
            </div>
          ) : <Spinner />
        )}

        {tab === 'APIs' && (
          apis ? (
            <div className="card">
              <h3 className="card-title">Endpoint Traffic (since last restart)</h3>
              {apis.endpoints.length === 0 ? <EmptyState message="No API traffic recorded yet." /> : (
                <table>
                  <thead><tr><th>Endpoint</th><th>Requests</th><th>Avg Latency</th><th>Errors</th></tr></thead>
                  <tbody>
                    {apis.endpoints.map((e) => (
                      <tr key={e.endpoint}>
                        <td>{e.endpoint}</td>
                        <td>{e.request_count}</td>
                        <td>{e.avg_latency_ms}ms</td>
                        <td>{e.error_count > 0 ? <span className="badge-pill badge-high">{e.error_count}</span> : '0'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          ) : <Spinner />
        )}

        {tab === 'Storage' && (
          storage ? (
            <div className="grid grid-2">
              <div className="card">
                <h3 className="card-title">Storage Backend: {storage.backend}</h3>
                <p className="text-sm text-slate">Uploads: {storage.uploads_folder_mb} MB · Avatars: {storage.avatars_folder_mb} MB</p>
              </div>
              {storage.disk && (
                <div className="card">
                  <h3 className="card-title">Disk Usage</h3>
                  <div className="flex-between mb-8">
                    <span className="text-sm">Used</span>
                    <span className="text-sm text-slate">{storage.disk.used_gb}GB / {storage.disk.total_gb}GB</span>
                  </div>
                  <ProgressBar value={storage.disk.used_percent} />
                </div>
              )}
            </div>
          ) : <Spinner />
        )}

        {tab === 'Active Users' && (
          activeUsers ? (
            <div className="card">
              <h3 className="card-title">Active in the Last 15 Minutes ({activeUsers.count})</h3>
              {activeUsers.active_users.length === 0 ? <EmptyState message="No active users right now." /> : (
                <table>
                  <thead><tr><th>Name</th><th>Role</th><th>Last Activity</th><th>Activity Timer</th></tr></thead>
                  <tbody>
                    {activeUsers.active_users.map((u) => (
                      <tr key={u.id}>
                        <td>{u.name}</td>
                        <td style={{ textTransform: 'capitalize' }}>{u.role}</td>
                        <td>{u.last_activity_path || '—'}</td>
                        <td>{u.seconds_since_active}s ago</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          ) : <Spinner />
        )}
      </div>
    </>
  )
}
