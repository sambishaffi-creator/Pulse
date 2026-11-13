import React, { useState } from 'react'
import StudyPulseLogo from '../components/StudyPulseLogo'
import { Link, useNavigate } from 'react-router-dom'
import client from '../api/client'
import { extractErrorMessage } from '../context/ToastContext'

export default function ForgotPassword() {
  const [email, setEmail] = useState('')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [demoToken, setDemoToken] = useState('')
  const navigate = useNavigate()

  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    setMessage('')
    setDemoToken('')
    setLoading(true)
    try {
      const res = await client.post('/auth/reset-password/request', { email })
      setMessage(res.data.message)
      if (res.data.demo_reset_token) setDemoToken(res.data.demo_reset_token)
    } catch (err) {
      setError(extractErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-card">
        <StudyPulseLogo className="auth-brand" />
        <h1 className="auth-title">Reset your password</h1>
        <p className="auth-subtitle">Enter your account email to receive a reset link.</p>

        <form onSubmit={handleSubmit}>
          <div className="field">
            <label htmlFor="forgotpassword-1">Email address</label>
            <input id="forgotpassword-1" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
          </div>
          {error && <p className="error-text">{error}</p>}
          {message && <p className="success-text">{message}</p>}
          {demoToken && (
            <div className="card mb-16" style={{ background: 'var(--surface-alt)' }}>
              <p className="text-sm text-slate mb-8">Email delivery isn't configured on this server, so here is your reset token directly:</p>
              <code style={{ wordBreak: 'break-all' }}>{demoToken}</code>
              <button type="button" className="btn btn-gold btn-sm mt-16"
                onClick={() => navigate(`/reset-password?token=${demoToken}`)}>
                Continue to reset →
              </button>
            </div>
          )}
          <button className="btn btn-primary btn-block" type="submit" disabled={loading}>
            {loading ? 'Sending...' : 'Send Reset Link'}
          </button>
        </form>

        <div className="text-center mt-16">
          <Link to="/login" className="link-gold text-sm">← Back to login</Link>
        </div>
      </div>
    </div>
  )
}
