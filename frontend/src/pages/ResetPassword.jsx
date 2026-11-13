import React, { useState } from 'react'
import StudyPulseLogo from '../components/StudyPulseLogo'
import { useNavigate, useSearchParams, Link } from 'react-router-dom'
import client from '../api/client'
import { extractErrorMessage } from '../context/ToastContext'

export default function ResetPassword() {
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const token = searchParams.get('token') || ''
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const [loading, setLoading] = useState(false)

  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    if (password !== confirm) {
      setError('Passwords do not match.')
      return
    }
    setLoading(true)
    try {
      await client.post('/auth/reset-password/confirm', { token, password })
      setSuccess('Password updated. Redirecting to login...')
      setTimeout(() => navigate('/login'), 1500)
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
        <h1 className="auth-title">Choose a new password</h1>
        <form onSubmit={handleSubmit}>
          <div className="field">
            <label htmlFor="resetpassword-1">New password</label>
            <input id="resetpassword-1" type="password" required value={password} onChange={(e) => setPassword(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="resetpassword-2">Confirm new password</label>
            <input id="resetpassword-2" type="password" required value={confirm} onChange={(e) => setConfirm(e.target.value)} />
          </div>
          {error && <p className="error-text">{error}</p>}
          {success && <p className="success-text">{success}</p>}
          <button className="btn btn-primary btn-block" type="submit" disabled={loading}>
            {loading ? 'Updating...' : 'Update Password'}
          </button>
        </form>
        <div className="text-center mt-16">
          <Link to="/login" className="link-gold text-sm">← Back to login</Link>
        </div>
      </div>
    </div>
  )
}
