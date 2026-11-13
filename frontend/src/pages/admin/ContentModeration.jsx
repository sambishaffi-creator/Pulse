import React, { useEffect, useState } from 'react'
import { parseServerTime } from '../../utils/serverTime'
import client from '../../api/client'
import { PageHeader, Spinner, EmptyState } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

export default function ContentModeration() {
  const { showToast } = useToast()
  const [uploads, setUploads] = useState([])
  const [loading, setLoading] = useState(true)

  const load = () => client.get('/admin/content/uploads').then((res) => setUploads(res.data.uploads)).catch((e) => showToast(extractErrorMessage(e), 'error')).finally(() => setLoading(false))
  useEffect(()=>{load()},[])

  const remove = async (id) => {
    if (!window.confirm('Remove this uploaded content for violating the acceptable-use policy? This cannot be undone.')) return
    try {
      await client.delete(`/admin/content/uploads/${id}`)
      showToast('Content removed.', 'success')
      load()
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    }
  }

  return (
    <>
      <PageHeader title="Content Moderation" />
      <div className="page-body">
        <div className="card">
          <p className="card-subtitle">Recently uploaded PDF notes across all students, for acceptable-use review.</p>
          {loading ? <Spinner /> : uploads.length === 0 ? <EmptyState message="No uploads yet." /> : (
            <table>
              <thead><tr><th>File</th><th>Topic</th><th>Status</th><th>Uploaded</th><th></th></tr></thead>
              <tbody>
                {uploads.map((u) => (
                  <tr key={u.id}>
                    <td>{u.file_name}</td>
                    <td>{u.topic_name || '—'}</td>
                    <td><span className={`badge-pill ${u.status === 'Completed' ? 'badge-low' : u.status === 'Failed' ? 'badge-high' : 'badge-medium'}`}>{u.status}</span></td>
                    <td>{parseServerTime(u.upload_date).toLocaleString()}</td>
                    <td><button className="btn btn-outline btn-sm" onClick={() => remove(u.id)}>Remove</button></td>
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
