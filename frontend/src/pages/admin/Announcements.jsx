import React, { useEffect, useState } from 'react'
import { parseServerTime } from '../../utils/serverTime'
import client from '../../api/client'
import { PageHeader, Spinner, EmptyState, Modal } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

const SEVERITY_LABEL = { info: 'Info', warning: 'Warning', critical: 'Critical / Downtime' }

export default function Announcements() {
  const { showToast } = useToast()
  const [items, setItems] = useState([])
  const [loading, setLoading] = useState(true)
  const [showModal, setShowModal] = useState(false)
  const [form, setForm] = useState({ title: '', message: '', severity: 'info', ends_at: '' })
  const [saving, setSaving] = useState(false)

  const load = () => client.get('/admin/announcements').then((res) => setItems(res.data.announcements)).catch((e) => showToast(extractErrorMessage(e), 'error')).finally(() => setLoading(false))
  useEffect(()=>{load()},[])

  const handleCreate = async (e) => {
    e.preventDefault()
    setSaving(true)
    try {
      const payload = { ...form }
      if (!payload.ends_at) delete payload.ends_at
      await client.post('/admin/announcements', payload)
      showToast('Announcement published to all users.', 'success')
      setShowModal(false)
      setForm({ title: '', message: '', severity: 'info', ends_at: '' })
      load()
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    } finally {
      setSaving(false)
    }
  }

  const toggleActive = async (a) => {
    try {
      await client.patch(`/admin/announcements/${a.id}`, { is_active: !a.is_active })
      showToast(a.is_active ? 'Announcement taken down.' : 'Announcement re-activated.', 'success')
      load()
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    }
  }

  const remove = async (id) => {
    if (!window.confirm('Permanently delete this announcement?')) return
    try {
      await client.delete(`/admin/announcements/${id}`)
      showToast('Announcement deleted.', 'success')
      load()
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    }
  }

  return (
    <>
      <PageHeader title="System Announcements" actions={
        <button className="btn btn-gold" onClick={() => setShowModal(true)}>+ New Announcement</button>
      } />
      <div className="page-body">
        <p className="text-sm text-slate mb-16">
          Published announcements appear as a banner to every logged-in user (student, admin, and super admin),
          and also as a notification in each user's Notification Centre — use this for maintenance windows,
          downtime, or other system-wide notices.
        </p>
        <div className="card">
          {loading ? <Spinner /> : items.length === 0 ? <EmptyState message="No announcements yet." /> : (
            <table>
              <thead><tr><th>Title</th><th>Severity</th><th>Message</th><th>Status</th><th>Posted</th><th></th></tr></thead>
              <tbody>
                {items.map((a) => (
                  <tr key={a.id}>
                    <td>{a.title}</td>
                    <td><span className={`badge-pill ${a.severity === 'critical' ? 'badge-high' : a.severity === 'warning' ? 'badge-medium' : 'badge-neutral'}`}>{SEVERITY_LABEL[a.severity]}</span></td>
                    <td style={{ maxWidth: 280 }}>{a.message}</td>
                    <td><span className={`badge-pill ${a.is_active ? 'badge-low' : 'badge-neutral'}`}>{a.is_active ? 'Active' : 'Taken down'}</span></td>
                    <td>{parseServerTime(a.created_at).toLocaleString()}</td>
                    <td>
                      <div className="flex-gap">
                        <button className="btn btn-outline btn-sm" onClick={() => toggleActive(a)}>{a.is_active ? 'Take down' : 'Reactivate'}</button>
                        <button className="btn btn-danger btn-sm" onClick={() => remove(a.id)}>Delete</button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {showModal && (
        <Modal title="New System Announcement" onClose={() => setShowModal(false)}>
          <form onSubmit={handleCreate}>
            <div className="field">
              <label htmlFor="announcements-1">Title</label>
              <input id="announcements-1" required value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })}
                placeholder="e.g. Scheduled Maintenance" />
            </div>
            <div className="field">
              <label htmlFor="announcements-2">Message</label>
              <textarea id="announcements-2" required rows={3} value={form.message} onChange={(e) => setForm({ ...form, message: e.target.value })}
                placeholder="e.g. The system will be briefly unavailable tonight from 11pm to 1am for scheduled maintenance." />
            </div>
            <div className="field">
              <label htmlFor="announcements-3">Severity</label>
              <select id="announcements-3" value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>
                <option value="info">Info (general notice)</option>
                <option value="warning">Warning (upcoming disruption)</option>
                <option value="critical">Critical (active downtime)</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="announcements-4">Auto-expire at (optional)</label>
              <input id="announcements-4" type="datetime-local" value={form.ends_at} onChange={(e) => setForm({ ...form, ends_at: e.target.value })} />
              <p className="hint-text">Leave blank to keep it active until you manually take it down.</p>
            </div>
            <button className="btn btn-primary btn-block" disabled={saving}>{saving ? 'Publishing...' : 'Publish to All Users'}</button>
          </form>
        </Modal>
      )}
    </>
  )
}
