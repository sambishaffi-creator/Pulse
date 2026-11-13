import React, { useEffect, useState } from 'react'
import client from '../../api/client'
import { PageHeader, StatCard, Spinner, EmptyState } from '../../components/UI'
import { extractErrorMessage } from '../../context/ToastContext'

// Static status = do the settings LOOK right. Live test = does the service really answer.
const LABEL = { ok: 'Looks right', warn: 'Needs attention', error: 'Problem', off: 'Not set / off' }
const BADGE = { ok: 'badge-low', warn: 'badge-medium', error: 'badge-high', off: 'badge-neutral' }
const LIVE_LABEL = { ok: 'Test passed', warn: 'Passed with a warning', error: 'Test failed', off: 'Not configured' }

function StatusBadge({ status, live }) {
  return <span className={`badge-pill ${BADGE[status] || 'badge-neutral'}`}>{(live ? LIVE_LABEL : LABEL)[status] || status}</span>
}

function ServiceCard({ service, result, busy, onTest }) {
  return (
    <div className="card mb-16" data-testid={`service-${service.id}`}>
      <div className="flex-between mb-8">
        <div>
          <h3 className="card-title" style={{ margin: 0 }}>{service.name}</h3>
          <p className="card-subtitle" style={{ margin: '4px 0 0' }}>{service.description}</p>
        </div>
        <div className="flex-gap">
          <StatusBadge status={service.status} />
          {service.can_test && (
            <button className="btn btn-outline btn-sm" disabled={busy} onClick={() => onTest(service.id)}>
              {busy ? 'Testing…' : 'Test now'}
            </button>
          )}
          {service.id === 'email' && (
            <button className="btn btn-outline btn-sm" disabled={busy} onClick={() => onTest('email', { send_test: true })}>
              Send test e-mail to me
            </button>
          )}
        </div>
      </div>
      <p className="text-sm text-slate">{service.summary}{service.note ? ` ${service.note}` : ''}</p>
      {service.id === 'ai' && service.extra?.providers?.length > 0 && (
        <p className="text-sm" data-testid="provider-order">
          Order tried: {service.extra.providers.map((p) => `${p.name} (${p.model})`).join(' → ')}
        </p>
      )}

      {result && (
        <div className="mt-8 mb-8" data-testid={`result-${service.id}`}>
          <StatusBadge status={result.status} live /> <span className="text-sm" style={{ whiteSpace: 'pre-line' }}>{result.message}</span>
          <div className="hint-text">Tested {new Date(result.checked_at).toLocaleTimeString()}</div>
        </div>
      )}

      {service.id === 'email' && service.extra?.outbox && (
        <p className="text-sm text-slate" data-testid="outbox">
          E-mail queue: {Object.entries(service.extra.outbox).map(([k, n]) => `${n} ${k}`).join(', ') || 'empty'}
          {service.extra.last_error ? ` · last error: ${service.extra.last_error}` : ''}
        </p>
      )}

      <div style={{ overflowX: 'auto' }}>
        <table>
          <thead><tr><th>Setting</th><th>Status</th><th>Value</th><th>What it means / where to get it</th></tr></thead>
          <tbody>
            {service.variables.map((v) => (
              <tr key={v.name}>
                <td><code>{v.name}</code>{v.required && <span className="hint-text"> required</span>}</td>
                <td><StatusBadge status={v.status} /></td>
                <td>{v.value != null ? v.value : v.set ? (v.secret ? '•••••• (set, hidden)' : '—') : <span className="text-slate">not set</span>}</td>
                <td className="text-sm">{v.message}{v.where ? <div className="hint-text">{v.where}</div> : null}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

export default function Configuration() {
  const [report, setReport] = useState(null)
  const [error, setError] = useState('')
  const [results, setResults] = useState({})
  const [busy, setBusy] = useState({})
  const [onlyProblems, setOnlyProblems] = useState(false)
  const [testingAll, setTestingAll] = useState(false)

  const load = () =>
    client.get('/superadmin/configuration').then((r) => { setReport(r.data); setError('') })
      .catch((err) => setError(extractErrorMessage(err, 'Could not load the configuration report.')))

  useEffect(() => { load() }, [])

  const test = async (id, body) => {
    setBusy((b) => ({ ...b, [id]: true }))
    try {
      const r = await client.post(`/superadmin/configuration/check/${id}`, body || {}, { timeout: 60000 })
      setResults((prev) => ({ ...prev, [id]: r.data }))
    } catch (err) {
      setResults((prev) => ({ ...prev, [id]: { status: 'error', message: extractErrorMessage(err, 'The test could not be run.'), checked_at: new Date().toISOString() } }))
    } finally {
      setBusy((b) => ({ ...b, [id]: false }))
    }
  }

  const testAll = async () => {
    setTestingAll(true)
    for (const s of report.services.filter((x) => x.can_test)) { await test(s.id) }
    setTestingAll(false)
  }

  if (error && !report) return <><PageHeader title="Configuration" /><div className="page-body"><p className="error-text">{error}</p></div></>
  if (!report) return <><PageHeader title="Configuration" /><div className="page-body"><Spinner /></div></>

  const shown = report.services.filter((s) => !onlyProblems || s.status === 'error' || s.status === 'warn')
  return (
    <>
      <PageHeader title="Configuration" actions={<>
        <button className="btn btn-outline btn-sm" onClick={load}>Refresh</button>
        <button className="btn btn-primary btn-sm" disabled={testingAll} onClick={testAll}>{testingAll ? 'Testing…' : 'Test all live services'}</button>
      </>} />
      <div className="page-body">
        <div className="grid grid-4 mb-16">
          <StatCard label="Look right" value={report.summary.ok} />
          <StatCard label="Need attention" value={report.summary.warn} />
          <StatCard label="Problems" value={report.summary.error} />
          <StatCard label="Not set / off" value={report.summary.off} />
        </div>
        <p className="text-sm text-slate mb-16">
          Environment: <strong>{report.environment}</strong>. This page shows whether each setting is present and sensible. Secret values are never shown.
          “Test now” really contacts the service; the AI test uses one small request from your quota. Changes are made in the Render dashboard
          (Environment tab); the app reads them on the next deploy.
        </p>
        <label className="flex-gap mb-16 text-sm">
          <input type="checkbox" checked={onlyProblems} onChange={(e) => setOnlyProblems(e.target.checked)} /> Show only services that need attention
        </label>
        {shown.length === 0 ? <EmptyState message="Nothing needs attention." /> :
          shown.map((s) => <ServiceCard key={s.id} service={s} result={results[s.id]} busy={!!busy[s.id]} onTest={test} />)}
      </div>
    </>
  )
}
