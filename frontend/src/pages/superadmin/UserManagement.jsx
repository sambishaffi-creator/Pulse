import React, { useEffect, useState } from 'react'
import client from '../../api/client'
import { PageHeader, Spinner, EmptyState, Modal } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

export default function UserManagement() {
  const { showToast } = useToast()
  const [users, setUsers] = useState([])
  const [loading, setLoading] = useState(true)
  const [filter, setFilter] = useState('all')
  const [showCreateAdmin, setShowCreateAdmin] = useState(false)
  const [form, setForm] = useState({ name: '', email: '', password: '' })
  const [saving, setSaving] = useState(false)

  const load = () => client.get('/superadmin/users').then((res) => setUsers(res.data.users)).catch((e) => showToast(extractErrorMessage(e), 'error')).finally(() => setLoading(false))
  useEffect(()=>{load()},[])

  const act = async (fn, successMsg) => {
    try {
      await fn()
      showToast(successMsg, 'success')
      load()
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    }
  }

  const promote = (id) => act(() => client.post(`/superadmin/users/${id}/promote`), 'User appointed as Administrator.')
  const revoke = (id) => act(() => client.post(`/superadmin/users/${id}/revoke`), 'Administrator rights revoked.')
  const toggleStatus = (u) => act(() => client.patch(`/superadmin/users/${u.id}/status`, { is_active: !u.is_active }), 'Status updated.')
  const remove = (u) => {
    if (!window.confirm(`Permanently remove ${u.name} (${u.email})? This cannot be undone.`)) return
    act(() => client.delete(`/superadmin/users/${u.id}`), 'User removed.')
  }
  const forceLogout = (u) => {
    if (!window.confirm(`Log ${u.name} out of every active session immediately?`)) return
    act(() => client.post(`/superadmin/users/${u.id}/force-logout`), 'User logged out everywhere.')
  }

  const handleCreateAdmin = async (e) => {
    e.preventDefault()
    setSaving(true)
    try {
      await client.post('/superadmin/create-admin', form)
      showToast('Administrator account created.', 'success')
      setShowCreateAdmin(false)
      setForm({ name: '', email: '', password: '' })
      load()
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    } finally {
      setSaving(false)
    }
  }

  const filtered = users.filter((u) => filter === 'all' ? true : u.role === filter)

  return (
    <>
      <PageHeader title="All Users & Administrators" actions={
        <button className="btn btn-gold" onClick={() => setShowCreateAdmin(true)}>+ Create Administrator</button>
      } />
      <div className="page-body">
        <div className="tabs">
          {['all', 'student', 'admin', 'superadmin'].map((f) => (
            <div key={f} className={`tab ${filter === f ? 'active' : ''}`} onClick={() => setFilter(f)} style={{ textTransform: 'capitalize' }}>
              {f === 'all' ? 'All' : f}
            </div>
          ))}
        </div>

        <div className="card">
          {loading ? <Spinner /> : filtered.length === 0 ? <EmptyState message="No users in this category." /> : (
            <table>
              <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Status</th><th></th></tr></thead>
              <tbody>
                {filtered.map((u) => (
                  <tr key={u.id}>
                    <td>{u.name} {u.is_protected && <span title="Protected Super Administrator">👑</span>}</td>
                    <td>{u.email}</td>
                    <td style={{ textTransform: 'capitalize' }}>{u.role}</td>
                    <td><span className={`badge-pill ${u.is_active ? 'badge-low' : 'badge-high'}`}>{u.is_active ? 'Active' : 'Inactive'}</span></td>
                    <td>
                      {u.is_protected ? (
                        <span className="text-sm text-slate">Protected — cannot be modified</span>
                      ) : (
                        <div className="flex-gap" style={{ flexWrap: 'wrap' }}>
                          {u.role === 'student' && <button className="btn btn-outline btn-sm" onClick={() => promote(u.id)}>Appoint Admin</button>}
                          {u.role === 'admin' && <button className="btn btn-outline btn-sm" onClick={() => revoke(u.id)}>Revoke Admin</button>}
                          <button className="btn btn-outline btn-sm" onClick={() => toggleStatus(u)}>{u.is_active ? 'Deactivate' : 'Activate'}</button>
                          <button className="btn btn-outline btn-sm" onClick={() => forceLogout(u)}>Force Logout</button>
                          <button className="btn btn-danger btn-sm" onClick={() => remove(u)}>Remove</button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {showCreateAdmin && (
        <Modal title="Create Administrator Account" onClose={() => setShowCreateAdmin(false)}>
          <form onSubmit={handleCreateAdmin}>
            <div className="field">
              <label htmlFor="usermanagement-1">Full name</label>
              <input id="usermanagement-1" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </div>
            <div className="field">
              <label htmlFor="usermanagement-2">Email</label>
              <input id="usermanagement-2" type="email" required value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
            </div>
            <div className="field">
              <label htmlFor="usermanagement-3">Temporary password</label>
              <input id="usermanagement-3" type="password" required value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
            </div>
            <button className="btn btn-primary btn-block" disabled={saving}>{saving ? 'Creating...' : 'Create Administrator'}</button>
          </form>
        </Modal>
      )}
    </>
  )
}
