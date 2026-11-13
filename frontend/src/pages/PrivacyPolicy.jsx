import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import client from '../api/client'
import StudyPulseLogo from '../components/StudyPulseLogo'

export default function PrivacyPolicy() {
  const [policy, setPolicy] = useState(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => { client.get('/privacy/policy').then((r) => setPolicy(r.data)).catch(() => setFailed(true)) }, [])
  return <main style={{ maxWidth: 820, margin: '0 auto', padding: '32px 20px' }}>
    <Link to="/" aria-label="StudyPulse home"><StudyPulseLogo variant="icon" size="md" /></Link>
    <h1>{policy?.title || 'Privacy Policy'}</h1>
    {failed && <p>The policy could not be loaded. Please try again.</p>}
    {!policy && !failed && <p>Loading…</p>}
    {policy && <>
      <p className="card-subtitle">Version {policy.version}</p>
      {(policy.sections || []).map((s) => <section key={s.heading}><h2>{s.heading}</h2><ul>{(s.body || []).map((b) => <li key={b}>{b}</li>)}</ul></section>)}
      <section><h2>AI use</h2>
        <div className="table-wrap"><table><thead><tr><th>Feature</th><th>What may be sent</th><th>If you opt out</th></tr></thead>
          <tbody>{(policy.ai_use?.features || []).map((f) => <tr key={f.feature}><td>{f.feature}</td><td>{f.sends}</td><td>{f.if_opted_out}</td></tr>)}</tbody></table></div>
        <p>Never sent to AI: {(policy.ai_use?.never_sent || []).join('; ')}.</p></section>
    </>}
    <p style={{ marginTop: 24 }}><Link to="/login">Back to sign in</Link></p>
  </main>
}
