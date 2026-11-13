import React, { useCallback, useEffect, useState } from 'react'
import client from '../../api/client'
import { PageHeader, Spinner, EmptyState } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

export default function PaymentReview() {
  const { showToast } = useToast()
  const [items, setItems] = useState(null)
  const load = useCallback(() => {
    client.get('/admin/payments/review').then((r) => setItems(r.data.payments || [])).catch((e) => { showToast(extractErrorMessage(e), 'error'); setItems([]) })
  }, [showToast])
  useEffect(() => { load() }, [load])

  const resolve = async (p, action) => {
    let reason = ''
    if (action === 'reject') {
      reason = window.prompt('Why is this payment being rejected? (shown in the audit log)') || ''
      if (!reason.trim()) return
    } else if (!window.confirm(`Confirm KES ${p.amount_kes} from ${p.user_email} was really received (check your M-Pesa statement, receipt ${p.mpesa_receipt || 'n/a'}). Activate the subscription?`)) return
    try {
      await client.post(`/admin/payments/${p.id}/resolve`, { action, reason })
      showToast(action === 'approve' ? 'Payment approved and subscription activated.' : 'Payment rejected.', 'success')
      load()
    } catch (e) { showToast(extractErrorMessage(e), 'error') }
  }

  return <>
    <PageHeader title="Payments needing review" />
    <div className="page-body"><div className="card">
      <p className="card-subtitle">Safaricom reported success, but the amount or phone number did not match what was requested. Compare each with your M-Pesa statement before deciding.</p>
      {items === null ? <Spinner /> : items.length === 0 ? <EmptyState message="Nothing is waiting for review." /> :
        <table><thead><tr><th>Student</th><th>Amount (KES)</th><th>Phone requested</th><th>Receipt</th><th>Why flagged</th><th /></tr></thead>
          <tbody>{items.map((p) => <tr key={p.id}><td>{p.user_name}<br /><small>{p.user_email}</small></td><td>{p.amount_kes}</td><td>{p.phone_number}</td><td>{p.mpesa_receipt || '—'}</td><td>{p.note}</td>
            <td><div className="flex-gap"><button className="btn btn-primary btn-sm" onClick={() => resolve(p, 'approve')}>Approve</button>
              <button className="btn btn-danger btn-sm" onClick={() => resolve(p, 'reject')}>Reject</button></div></td></tr>)}</tbody></table>}
    </div></div>
  </>
}
