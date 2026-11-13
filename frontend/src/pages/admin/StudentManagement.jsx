import React, { useEffect, useState } from 'react'
import { parseServerTime } from '../../utils/serverTime'
import client from '../../api/client'
import { PageHeader, Spinner, EmptyState } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

export default function StudentManagement() {
  const { showToast } = useToast()
  const [students, setStudents] = useState([])
  const [loading, setLoading] = useState(true)

  const load = () => client.get('/admin/users').then((res) => setStudents(res.data.users)).catch((e) => showToast(extractErrorMessage(e), 'error')).finally(() => setLoading(false))
  useEffect(()=>{load()},[])

  const toggleStatus = async (s) => {
    try {
      await client.patch(`/admin/users/${s.id}/status`, { is_active: !s.is_active })
      showToast(`${s.name} is now ${!s.is_active ? 'active' : 'deactivated'}.`, 'success')
      load()
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    }
  }

  return (
    <>
      <PageHeader title="Student Accounts" />
      <div className="page-body">
        <div className="card">
          {loading ? <Spinner /> : students.length === 0 ? <EmptyState message="No student accounts yet." /> : (
            <table>
              <thead><tr><th>Name</th><th>Email</th><th>Registered</th><th>Last Login</th><th>Status</th><th></th></tr></thead>
              <tbody>
                {students.map((s) => (
                  <tr key={s.id}>
                    <td>{s.name}</td>
                    <td>{s.email}</td>
                    <td>{parseServerTime(s.created_at).toLocaleDateString()}</td>
                    <td>{s.last_login ? parseServerTime(s.last_login).toLocaleDateString() : 'Never'}</td>
                    <td><span className={`badge-pill ${s.is_active ? 'badge-low' : 'badge-high'}`}>{s.is_active ? 'Active' : 'Inactive'}</span></td>
                    <td><button className="btn btn-outline btn-sm" onClick={() => toggleStatus(s)}>{s.is_active ? 'Deactivate' : 'Activate'}</button></td>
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
