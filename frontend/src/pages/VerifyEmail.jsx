import React, { useEffect, useState } from 'react'
import StudyPulseLogo from '../components/StudyPulseLogo'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import client from '../api/client'
import { extractErrorMessage } from '../context/ToastContext'

// The server will not send a second code within its cooldown (60s by default). Remember when the next code may be
// requested, per address, so the countdown survives a refresh and starts right after sign-up (a code was just sent).
const COOLDOWN = 60
const key = (email) => `sp_resend_until:${String(email || '').trim().toLowerCase()}`
const secondsLeft = (email) => {
  try { return Math.max(0, Math.ceil((Number(sessionStorage.getItem(key(email))) - Date.now()) / 1000)) || 0 } catch { return 0 }
}
const startCooldown = (email, seconds) => {
  try { sessionStorage.setItem(key(email), String(Date.now() + seconds * 1000)) } catch { /* private mode: the in-page timer still works */ }
}

export default function VerifyEmail() {
  const location = useLocation()
  const navigate = useNavigate()
  const [email, setEmail] = useState(location.state?.email || '')
  const [otp, setOtp] = useState('')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [resending, setResending] = useState(false)
  const [wait, setWait] = useState(() => {   // seconds until another code may be requested
    const from = location.state?.email
    if (from && location.state?.codeSent && !secondsLeft(from)) startCooldown(from, COOLDOWN)   // just came from sign-up
    return from ? secondsLeft(from) : 0
  })

  useEffect(() => { setWait(secondsLeft(email)) }, [email])   // each address has its own cooldown

  useEffect(() => {
    if (wait <= 0) return undefined
    const id = setTimeout(() => setWait((w) => w - 1), 1000)
    return () => clearTimeout(id)
  }, [wait])

  const verify = async (e) => {
    e.preventDefault()
    setError(''); setMessage('')
    setLoading(true)
    try {
      await client.post('/auth/verify-email', { email, otp })
      setMessage('Email verified successfully. Redirecting you to sign in…')
      setTimeout(() => navigate('/login'), 1000)
    } catch (err) {
      setError(extractErrorMessage(err, 'The verification code is invalid or expired.'))
    } finally { setLoading(false) }
  }

  const resend = async () => {
    setError(''); setMessage(''); setResending(true)
    try {
      const res = await client.post('/auth/resend-verification', { email })
      const seconds = Number(res.data?.retry_after) || COOLDOWN
      // The server answers the same way whether or not the address is registered (so nobody can probe for accounts).
      setMessage(`If ${email} has an account that is not verified yet, a new code is on its way. Check your inbox and spam folder. Only the newest code works.`)
      startCooldown(email, seconds); setWait(seconds)
    } catch (err) {
      if (err.response?.status === 429) {
        setError('Too many requests. You can ask for at most 5 new codes per hour. Please try again later.')
        startCooldown(email, COOLDOWN); setWait(COOLDOWN)
      } else {
        setError(extractErrorMessage(err, 'Could not resend the verification code.'))
      }
    } finally { setResending(false) }
  }

  return <div className="auth-page">
    <div className="auth-art"><div className="auth-art-grid"/><div className="auth-art-copy">
      <span className="eyebrow"><span/> Secure your account</span>
      <h2>Verify once.<br/><em>Study securely.</em></h2>
      <p>Your email keeps important StudyPulse account and learning updates reachable across your devices.</p>
    </div></div>
    <div className="auth-card">
      <StudyPulseLogo className="auth-brand" />
      <h1>Verify your email</h1>
      <p className="auth-subtitle">Enter the 6-digit code we sent to your email. The code expires shortly and can only be used once.</p>
      <p className="auth-subtitle" style={{fontSize:'0.9em'}}>No code yet? Check your spam folder, then use Resend code below. Already have an account with this email? <Link to="/login">Sign in</Link> or <Link to="/forgot-password">reset your password</Link>.</p>
      <form onSubmit={verify}>
        <div className="field"><label htmlFor="verify-email-address">Email address</label><input id="verify-email-address" type="email" required value={email} onChange={e=>setEmail(e.target.value)} autoComplete="email"/></div>
        <div className="field"><label htmlFor="verify-email-code">Verification code</label><input id="verify-email-code" inputMode="numeric" pattern="[0-9]{6}" maxLength={6} required value={otp} onChange={e=>setOtp(e.target.value.replace(/\D/g,'').slice(0,6))} placeholder="000000" autoComplete="one-time-code"/></div>
        {error && <p className="error-text" role="alert">{error}</p>}
        {message && <p className="success-text" role="status" aria-live="polite">{message}</p>}
        <button className="btn btn-primary btn-block btn-lg" disabled={loading}>{loading ? 'Verifying…' : 'Verify email →'}</button>
      </form>
      <div className="resend-row">
        <span>Didn&apos;t get the code?</span>
        <button className="resend-btn" type="button" onClick={resend} disabled={resending || !email || wait > 0}>
          {resending ? 'Sending…' : wait > 0 ? `Resend code in ${wait}s` : 'Resend code'}
        </button>
      </div>
      {!email && <p className="hint-text">Type your email address above to enable resending.</p>}
      <div className="auth-links"><Link to="/login">Back to sign in</Link></div>
    </div>
  </div>
}
