import React, { useCallback, useEffect, useState } from 'react'
import client from '../api/client'
import { useAuth } from '../context/AuthContext'
import { useToast, extractErrorMessage } from '../context/ToastContext'

const when = (iso) => new Date(iso + (iso.endsWith('Z') ? '' : 'Z')).toLocaleString()

/** Lists the devices signed in to this account and lets the user sign any of them out. */
export default function DeviceSessions() {
  const { showToast } = useToast()
  const { logout } = useAuth()
  const [sessions, setSessions] = useState(null)

  const load = useCallback(() => {
    client.get('/profile/sessions').then((r) => setSessions(r.data.sessions || [])).catch(() => setSessions([]))
  }, [])
  useEffect(() => { load() }, [load])

  const revoke = async (id) => {
    try { await client.delete(`/profile/sessions/${id}`); showToast('Device signed out.', 'success'); load() }
    catch (e) { showToast(extractErrorMessage(e), 'error') }
  }
  const signOutEverywhere = async () => {
    if (!window.confirm('Sign out of every device, including this one?')) return
    try { await client.post('/auth/logout-all') } catch (e) { showToast(extractErrorMessage(e), 'error'); return }
    logout()
  }

  return <div className="card">
    <h3 className="card-title">Signed-in devices</h3>
    <p className="hint-text">If you do not recognise a device, sign it out and change your password.</p>
    {sessions === null ? <p>Loading…</p> : <div className="stack">{sessions.map((s) => <div className="list-row" key={s.id}>
      <div><strong>{s.device}{s.current && ' (this device)'}</strong>
        <small>{s.ip || 'unknown address'} · signed in {when(s.signed_in_at)} · last active {when(s.last_seen)}</small></div>
      {!s.current && <button className="btn btn-outline btn-sm" onClick={() => revoke(s.id)}>Sign out</button>}
    </div>)}</div>}
    <button className="btn btn-danger btn-sm" style={{ marginTop: 12 }} onClick={signOutEverywhere}>Sign out of all devices</button>
  </div>
}
