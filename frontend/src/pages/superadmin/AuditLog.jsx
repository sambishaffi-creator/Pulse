import React, { useEffect, useState } from 'react'
import { parseServerTime } from '../../utils/serverTime'
import client from '../../api/client'
import { PageHeader, Spinner, EmptyState } from '../../components/UI'

export default function AuditLog() {
  const [logs, setLogs] = useState(null)

  useEffect(() => {
    client.get('/superadmin/audit-log').then((res) => setLogs(res.data.audit_log)).catch(() => {})
  }, [])

  if (!logs) return <div className="page-body"><Spinner /></div>

  return (
    <>
      <PageHeader title="System Audit Log" />
      <div className="page-body">
        <div className="card">
          <p className="card-subtitle">Every administrative and super-administrative action is recorded here for institutional accountability.</p>
          {logs.length === 0 ? <EmptyState message="No actions recorded yet." /> : (
            <table>
              <thead><tr><th>When</th><th>Actor</th><th>Action</th><th>Target</th><th>Details</th></tr></thead>
              <tbody>
                {logs.map((l) => (
                  <tr key={l.id}>
                    <td>{parseServerTime(l.created_at).toLocaleString()}</td>
                    <td>{l.actor_email}</td>
                    <td>{l.action}</td>
                    <td>{l.target_type ? `${l.target_type} #${l.target_id}` : '—'}</td>
                    <td>{l.details}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </>
  )
}
