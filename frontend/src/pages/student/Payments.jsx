import React, { useEffect, useState } from 'react'
import { parseServerTime } from '../../utils/serverTime'
import client from '../../api/client'
import { PageHeader, Spinner, EmptyState } from '../../components/UI'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

export default function Payments() {
  const { showToast } = useToast()
  const [plans, setPlans] = useState([])
  const [subscription, setSubscription] = useState(null)
  const [phone, setPhone] = useState('')
  const [selectedPlan, setSelectedPlan] = useState(null)
  const [loading, setLoading] = useState(true)
  const [paying, setPaying] = useState(false)
  const [statusMessage, setStatusMessage] = useState('')

  const load = () => {
    Promise.all([client.get('/payments/plans'), client.get('/payments/my-subscription')])
      .then(([p, s]) => {
        setPlans(p.data.plans)
        setSubscription(s.data.subscription)
      }).catch(() => {}).finally(() => setLoading(false))
  }
  useEffect(()=>{load()},[])

  const pay = async (e) => {
    e.preventDefault()
    if (!selectedPlan) {
      showToast('Choose a plan first.', 'error')
      return
    }
    setPaying(true)
    setStatusMessage('')
    try {
      const res = await client.post('/payments/stkpush', { plan_id: selectedPlan, phone_number: phone })
      setStatusMessage(res.data.message)
      showToast('Check your phone for the M-Pesa prompt.', 'success')
    } catch (err) {
      showToast(extractErrorMessage(err, 'Could not start payment.'), 'error')
    } finally {
      setPaying(false)
    }
  }

  if (loading) return <div className="page-body"><Spinner /></div>

  return (
    <>
      <PageHeader title="Subscription & Payments" />
      <div className="page-body">
        <div className="card mb-24">
          <h3 className="card-title">Current Subscription</h3>
          {subscription ? (
            <>
              <p className="text-sm">Plan: <strong>{subscription.plan?.name}</strong></p>
              <p className="text-sm text-slate">Active until {parseServerTime(subscription.expires_at).toLocaleDateString()}</p>
            </>
          ) : (
            <EmptyState message="No active subscription." />
          )}
        </div>

        <div className="card">
          <h3 className="card-title">Subscribe via M-Pesa</h3>
          <p className="card-subtitle">You'll receive an M-Pesa prompt on your phone to complete payment.</p>
          <form onSubmit={pay}>
            <div className="grid grid-3 mb-16">
              {plans.map((plan) => (
                <div
                  key={plan.id}
                  className="card"
                  style={{
                    cursor: 'pointer',
                    borderColor: selectedPlan === plan.id ? 'var(--gold)' : 'var(--border)',
                    borderWidth: selectedPlan === plan.id ? 2 : 1,
                  }}
                  onClick={() => setSelectedPlan(plan.id)}
                >
                  <strong>{plan.name}</strong>
                  <div className="stat-value" style={{ fontSize: 22, marginTop: 8 }}>KSh {plan.price_kes}</div>
                  <p className="text-sm text-slate mt-8">{plan.description}</p>
                </div>
              ))}
            </div>
            <div className="field" style={{ maxWidth: 320 }}>
              <label htmlFor="payments-1">M-Pesa phone number</label>
              <input id="payments-1" required value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="e.g. 0712345678" />
            </div>
            {statusMessage && <p className="success-text">{statusMessage}</p>}
            <button className="btn btn-gold" disabled={paying}>{paying ? 'Sending prompt...' : 'Pay with M-Pesa'}</button>
          </form>
        </div>
      </div>
    </>
  )
}
