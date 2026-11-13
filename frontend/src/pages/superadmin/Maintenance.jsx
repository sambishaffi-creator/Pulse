import React, { useEffect, useState } from 'react'
import { parseServerTime } from '../../utils/serverTime'
import client from '../../api/client'
import { PageHeader, Spinner, EmptyState } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

const FEATURE_LABELS = {
  registration_enabled: 'New Student Registration',
  pdf_uploads_enabled: 'PDF Note Uploads',
  quiz_taking_enabled: 'Quiz Taking',
}

const LEVEL_NAMES = { off: 'Normal operation', read_only: 'Read-only', full: 'Full maintenance' }

// Turn a failed request into a sentence that says what to do, not just "Network Error".
function describeFailure(err) {
  if (err.code === 'ECONNABORTED') return 'The server took too long to answer. Check the connection and try again.'
  if (!err.response) return 'Could not reach the server. Check the connection and try again.'
  if (err.response.status === 403 && /csrf/i.test(err.response.data?.error || '')) return 'Your session security token is out of date. Refresh the page and try again.'
  if (err.response.status === 401) return 'Your session has expired. Sign in again.'
  return extractErrorMessage(err, 'The change was refused by the server.')
}

export default function Maintenance() {
  const { showToast } = useToast()
  const [state, setState] = useState(null)
  const [message, setMessage] = useState('')
  const [bans, setBans] = useState([])
  const [newIp, setNewIp] = useState('')
  const [newReason, setNewReason] = useState('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState('')            // which switch is being saved; stops double-clicks
  const [loadError, setLoadError] = useState('')

  const load = () => {
    Promise.all([client.get('/superadmin/maintenance'), client.get('/superadmin/ip-bans')])
      .then(([m, b]) => {
        setState(m.data)
        setMessage(m.data.message || '')
        setBans(b.data.ip_bans)
        setLoadError('')
      }).catch((err) => setLoadError(describeFailure(err))).finally(() => setLoading(false))
  }
  useEffect(()=>{load()},[])

  const setLevel = async (level) => {
    if (busy) return
    setBusy(`level:${level}`)
    try {
      const res = await client.post('/superadmin/maintenance/level', { level, message })
      if (res.data.state) setState(res.data.state)          // show what the server saved, even if a reload would fail
      showToast(res.data.message, 'success')
    } catch (err) {
      showToast(describeFailure(err), 'error')
    } finally { setBusy('') }
  }

  const toggleFeature = async (feature, enabled) => {
    if (busy) return
    setBusy(`feature:${feature}`)
    try {
      const res = await client.post('/superadmin/maintenance/feature', { feature, enabled })
      if (res.data.state) setState(res.data.state)
      showToast(`${FEATURE_LABELS[feature]} ${enabled ? 'enabled' : 'paused'}.`, 'success')
    } catch (err) {
      showToast(describeFailure(err), 'error')
    } finally { setBusy('') }
  }

  const addBan = async (e) => {
    e.preventDefault()
    try {
      await client.post('/superadmin/ip-bans', { ip_address: newIp, reason: newReason })
      showToast('IP address banned.', 'success')
      setNewIp('')
      setNewReason('')
      load()
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    }
  }

  const removeBan = async (id) => {
    try {
      await client.delete(`/superadmin/ip-bans/${id}`)
      showToast('IP address unbanned.', 'success')
      load()
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    }
  }

  if (loading) return <div className="page-body"><Spinner /></div>
  if (!state) return <div className="page-body"><div className="card"><h3 className="card-title">Could not load maintenance settings</h3><p className="card-subtitle">{loadError}</p><button className="btn btn-gold" onClick={() => { setLoading(true); load() }}>Try again</button></div></div>

  return (
    <>
      <PageHeader title="Maintenance & Kill Switches" />
      <div className="page-body">
        <div className="card mb-24">
          <h3 className="card-title">System Availability</h3>
          <p className="card-subtitle">
            "Read-only" lets students keep viewing everything but blocks new writes (uploads, quiz submissions, edits).
            "Full maintenance" blocks all access except for you. You are always exempt from both.
          </p>
          <div className="field">
            <label htmlFor="maintenance-1">Message shown to users (optional)</label>
            <input id="maintenance-1" value={message} onChange={(e) => setMessage(e.target.value)} placeholder="e.g. Scheduled maintenance until 2am" />
          </div>
          <div className="flex-gap">
            <button className={`btn ${state.level === 'off' ? 'btn-gold' : 'btn-outline'}`} aria-pressed={state.level === 'off'} disabled={!!busy} onClick={() => setLevel('off')}>Normal Operation</button>
            <button className={`btn ${state.level === 'read_only' ? 'btn-gold' : 'btn-outline'}`} aria-pressed={state.level === 'read_only'} disabled={!!busy} onClick={() => setLevel('read_only')}>Read-Only Mode</button>
            <button className={`btn ${state.level === 'full' ? 'btn-danger' : 'btn-outline'}`} aria-pressed={state.level === 'full'} disabled={!!busy} onClick={() => setLevel('full')}>Full Maintenance</button>
          </div>
          <p className="text-sm text-slate mt-16" role="status">Current level: <strong>{LEVEL_NAMES[state.level] || state.level}</strong>{busy.startsWith('level:') && ' (saving…)'}</p>
        </div>

        <div className="card mb-24">
          <h3 className="card-title">Feature Kill-Switches</h3>
          <p className="card-subtitle">Pause a specific feature without taking the whole system offline.</p>
          {Object.entries(FEATURE_LABELS).map(([key, label]) => (
            <div key={key} className="flex-between mb-16">
              <span className="text-sm">{label}</span>
              <button
                className={`btn btn-sm ${state.features[key] ? 'btn-outline' : 'btn-danger'}`}
                disabled={!!busy}
                onClick={() => toggleFeature(key, !state.features[key])}
              >
                {state.features[key] ? 'Enabled — Click to Pause' : 'Paused — Click to Enable'}
              </button>
            </div>
          ))}
        </div>

        <div className="card">
          <h3 className="card-title">IP Ban List</h3>
          <form onSubmit={addBan} className="flex-gap mb-16" style={{ alignItems: 'flex-end', flexWrap: 'wrap' }}>
            <div className="field" style={{ marginBottom: 0 }}>
              <label htmlFor="maintenance-2">IP address</label>
              <input id="maintenance-2" required value={newIp} onChange={(e) => setNewIp(e.target.value)} placeholder="e.g. 41.90.64.12" />
            </div>
            <div className="field" style={{ marginBottom: 0 }}>
              <label htmlFor="maintenance-3">Reason (optional)</label>
              <input id="maintenance-3" value={newReason} onChange={(e) => setNewReason(e.target.value)} placeholder="e.g. Repeated brute-force attempts" />
            </div>
            <button className="btn btn-gold">Ban IP</button>
          </form>
          {bans.length === 0 ? <EmptyState message="No IP addresses currently banned." /> : (
            <table>
              <thead><tr><th>IP Address</th><th>Reason</th><th>Banned</th><th></th></tr></thead>
              <tbody>
                {bans.map((b) => (
                  <tr key={b.id}>
                    <td>{b.ip_address}</td>
                    <td>{b.reason || '—'}</td>
                    <td>{parseServerTime(b.created_at).toLocaleString()}</td>
                    <td><button className="btn btn-outline btn-sm" onClick={() => removeBan(b.id)}>Unban</button></td>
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
