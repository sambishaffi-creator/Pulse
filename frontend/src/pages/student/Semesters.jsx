import React, { useEffect, useState } from 'react'
import client from '../../api/client'
import { PageHeader, Modal, EmptyState, Spinner } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

const emptyForm = { semester_name: '', start_date: '', end_date: '' }

export default function Semesters() {
  const { showToast } = useToast()
  const [semesters, setSemesters] = useState([])
  const [loading, setLoading] = useState(true)
  const [showModal, setShowModal] = useState(false)
  const [editingId, setEditingId] = useState(null) // null = creating, otherwise editing this semester's id
  const [form, setForm] = useState(emptyForm)
  const [saving, setSaving] = useState(false)

  const load = () => {
    client.get('/semesters').then((res) => setSemesters(res.data.semesters)).catch((e) => showToast(extractErrorMessage(e), 'error')).finally(() => setLoading(false))
  }
  useEffect(()=>{load()},[])

  const openCreateModal = () => {
    setEditingId(null)
    setForm(emptyForm)
    setShowModal(true)
  }

  const openEditModal = (semester) => {
    setEditingId(semester.id)
    setForm({
      semester_name: semester.semester_name,
      start_date: semester.start_date,
      end_date: semester.end_date,
    })
    setShowModal(true)
  }

  const handleSubmit = async (e) => {
    e.preventDefault()
    setSaving(true)
    try {
      if (editingId) {
        const res = await client.put(`/semesters/${editingId}`, form)
        showToast(res.data.message, 'success')
      } else {
        const res = await client.post('/semesters', form)
        showToast(res.data.warning || res.data.message, res.data.warning ? 'error' : 'success')
      }
      setShowModal(false)
      setForm(emptyForm)
      setEditingId(null)
      load()
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = async (id) => {
    if (!window.confirm('Delete this semester and all its units, topics, notes, and scores?')) return
    try {
      await client.delete(`/semesters/${id}`)
      showToast('Semester deleted.', 'success')
      load()
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    }
  }

  return (
    <>
      <PageHeader title="Semester Management" actions={
        <button className="btn btn-gold" onClick={openCreateModal}>+ Add Semester</button>
      } />
      <div className="page-body">
        <div className="card">
          {loading ? <Spinner /> : semesters.length === 0 ? (
            <EmptyState message="No semesters yet. Create one to start organising your units." />
          ) : (
            <table>
              <thead><tr><th>Name</th><th>Start</th><th>End</th><th>Status</th><th></th></tr></thead>
              <tbody>
                {semesters.map((s) => (
                  <tr key={s.id}>
                    <td>{s.semester_name}</td>
                    <td>{s.start_date}</td>
                    <td>{s.end_date}</td>
                    <td><span className={`badge-pill ${s.status === 'Active' ? 'badge-low' : 'badge-neutral'}`}>{s.status}</span></td>
                    <td>
                      <div className="flex-gap">
                        <button
                          className="btn btn-outline btn-sm"
                          onClick={() => openEditModal(s)}
                          disabled={s.status === 'Closed'}
                          title={s.status === 'Closed' ? 'Closed semesters cannot be edited' : 'Edit this semester'}
                        >
                          Edit
                        </button>
                        <button className="btn btn-outline btn-sm" onClick={() => handleDelete(s.id)}>Delete</button>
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
        <Modal title={editingId ? 'Edit Semester' : 'Add Semester'} onClose={() => setShowModal(false)}>
          <form onSubmit={handleSubmit}>
            <div className="field">
              <label htmlFor="semesters-1">Semester name</label>
              <input id="semesters-1" required value={form.semester_name}
                onChange={(e) => setForm({ ...form, semester_name: e.target.value })}
                placeholder="e.g. September 2026 Trimester" />
            </div>
            <div className="field">
              <label htmlFor="semesters-2">Start date</label>
              <input id="semesters-2" type="date" required value={form.start_date}
                onChange={(e) => setForm({ ...form, start_date: e.target.value })} />
            </div>
            <div className="field">
              <label htmlFor="semesters-3">End date</label>
              <input id="semesters-3" type="date" required value={form.end_date}
                onChange={(e) => setForm({ ...form, end_date: e.target.value })} />
            </div>
            <button className="btn btn-primary btn-block" disabled={saving}>
              {saving ? 'Saving...' : editingId ? 'Save Changes' : 'Create Semester'}
            </button>
          </form>
        </Modal>
      )}
    </>
  )
}
