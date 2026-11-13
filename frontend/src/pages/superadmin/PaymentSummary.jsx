import React, { useEffect, useState, useCallback } from 'react'
import client from '../../api/client'
import { PageHeader, StatCard, EmptyState, Spinner } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

const kes = (n) => `KES ${Number(n || 0).toLocaleString('en-KE', { maximumFractionDigits: 0 })}`
const STATUS_LABEL = { success: 'Paid', pending: 'Waiting for M-Pesa', failed: 'Failed', cancelled: 'Cancelled', review: 'Needs review' }
const FILTERS = [['', 'All'], ['success', 'Paid'], ['pending', 'Waiting'], ['review', 'Needs review'], ['failed', 'Failed'], ['cancelled', 'Cancelled']]

export default function PaymentSummary() {
  const { showToast } = useToast()
  const [summary, setSummary] = useState(null)
  const [error, setError] = useState('')
  const [rows, setRows] = useState([])
  const [total, setTotal] = useState(0)
  const [status, setStatus] = useState('')
  const [q, setQ] = useState('')
  const [term, setTerm] = useState('')
  const [page, setPage] = useState(1)
  const PER = 25

  useEffect(() => {
    client.get('/superadmin/payments/summary').then((r) => setSummary(r.data)).catch((e) => setError(extractErrorMessage(e, 'Could not load the payment summary.')))
  }, [])

  const loadRows = useCallback(() => {
    client.get('/superadmin/payments', { params: { status, q: term, page, per_page: PER } })
      .then((r) => { setRows(r.data.payments); setTotal(r.data.total) })
      .catch((e) => showToast(extractErrorMessage(e), 'error'))
  }, [status, term, page, showToast])
  useEffect(() => { loadRows() }, [loadRows])

  const exportCsv = async () => {
    try {
      const res = await client.get('/superadmin/payments/export.csv', { params: { status, q: term }, responseType: 'blob' })
      const url = URL.createObjectURL(res.data)
      const a = document.createElement('a'); a.href = url; a.download = 'studypulse-payments.csv'; a.click()
      URL.revokeObjectURL(url)
    } catch (e) { showToast(extractErrorMessage(e, 'Export failed.'), 'error') }
  }

  if (error) return <div className="page-body"><div className="card" role="alert"><h3 className="card-title">Payment summary unavailable</h3><p className="card-subtitle">{error}</p></div></div>
  if (!summary) return <div className="page-body"><Spinner /></div>
  const s = summary.students
  const pages = Math.max(1, Math.ceil(total / PER))

  return (
    <>
      <PageHeader title="Payments & Subscribers" actions={<button className="btn btn-outline btn-sm" onClick={exportCsv}>Download CSV</button>} />
      <div className="page-body">
        <div className="card" role="status"><h3 className="card-title">Summary</h3><p>{summary.statement}</p></div>

        <div className="grid grid-4 mt-16">
          <StatCard label="Students who have paid" value={`${s.paid_ever} / ${s.total}`} sub={`${s.conversion_percent}% of all students`} />
          <StatCard label="Active subscribers now" value={s.active_now} sub={s.expiring_within_7_days ? `${s.expiring_within_7_days} expiring within 7 days` : 'none expiring soon'} />
          <StatCard label="Collected this month" value={kes(summary.revenue_kes.this_month)} sub={`${kes(summary.revenue_kes.total)} all time`} />
          <StatCard label="Never paid" value={s.never_paid} sub={`${summary.payments_by_status.review} need review · ${summary.payments_by_status.pending} waiting`} />
        </div>

        <div className="grid grid-2 mt-16">
          <div className="card">
            <h3 className="card-title">Revenue, last 6 months</h3>
            {(() => { const max = Math.max(1, ...summary.monthly.map((m) => m.revenue_kes)); return summary.monthly.map((m) => (
              <div key={m.month} className="flex-between text-sm" style={{ gap: 12, margin: '6px 0' }}>
                <span style={{ width: 70 }}>{m.month}</span>
                <span style={{ flex: 1, background: 'var(--surface-alt)', borderRadius: 6, height: 10 }}><span style={{ display: 'block', width: `${(m.revenue_kes / max) * 100}%`, height: '100%', borderRadius: 6, background: 'var(--purple)' }} /></span>
                <strong style={{ width: 110, textAlign: 'right' }}>{kes(m.revenue_kes)}</strong>
              </div>)) })()}
          </div>
          <div className="card">
            <h3 className="card-title">By plan</h3>
            {summary.by_plan.length === 0 ? <p className="card-subtitle">No paid subscriptions yet.</p> : summary.by_plan.map((p) => (
              <div key={p.plan} className="flex-between text-sm" style={{ margin: '8px 0' }}><span>{p.plan} · {p.payments} payment(s)</span><strong>{kes(p.revenue_kes)}</strong></div>))}
          </div>
        </div>

        <div className="card mt-16">
          <h3 className="card-title">All payments</h3>
          <div className="flex-between" style={{ gap: 12, flexWrap: 'wrap', margin: '10px 0' }}>
            <div role="group" aria-label="Filter by status" style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {FILTERS.map(([value, label]) => <button key={label} className={`btn btn-sm ${status === value ? 'btn-gold' : 'btn-outline'}`} aria-pressed={status === value} onClick={() => { setStatus(value); setPage(1) }}>{label}</button>)}
            </div>
            <form onSubmit={(e) => { e.preventDefault(); setTerm(q.trim()); setPage(1) }} style={{ display: 'flex', gap: 6 }}>
              <input aria-label="Search payments" placeholder="Name, email, receipt or phone" value={q} onChange={(e) => setQ(e.target.value)} />
              <button className="btn btn-outline btn-sm">Search</button>
            </form>
          </div>
          {rows.length === 0 ? <EmptyState message="No payments match." /> : (
            <div className="table-wrap">
              <table><thead><tr><th>Date</th><th>Student</th><th>Plan</th><th>Amount</th><th>Receipt</th><th>Status</th></tr></thead>
                <tbody>{rows.map((r) => (
                  <tr key={r.id}><td>{r.date ? new Date(r.date).toLocaleDateString() : ''}</td><td>{r.student}<div className="text-sm text-slate">{r.email}</div></td><td>{r.plan || '-'}</td><td>{kes(r.amount_kes)}</td><td>{r.receipt || '-'}</td><td>{STATUS_LABEL[r.status] || r.status}</td></tr>))}
                </tbody></table>
            </div>)}
          <div className="flex-between mt-16"><span className="text-sm text-slate">{total} payment(s)</span>
            <span><button className="btn btn-outline btn-sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button> <span className="text-sm">Page {page} of {pages}</span> <button className="btn btn-outline btn-sm" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button></span></div>
        </div>
      </div>
    </>
  )
}
