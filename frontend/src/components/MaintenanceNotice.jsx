import React, { useEffect, useState } from 'react'

// Shown to students while the Super Administrator has maintenance switched on (the API answers 503 + "maintenance").
// client.js raises the 'sp:maintenance' event; it clears itself as soon as the server answers normally again.
export default function MaintenanceNotice() {
  const [notice, setNotice] = useState(null)
  useEffect(() => {
    const on = (e) => setNotice(e.detail?.active ? { message: e.detail.message } : null)
    window.addEventListener('sp:maintenance', on)
    return () => window.removeEventListener('sp:maintenance', on)
  }, [])
  if (!notice) return null
  return <div className="maint-notice" role="alert"><strong>StudyPulse is in maintenance.</strong> <span>{notice.message || 'Some actions are paused for a short while. Please try again shortly.'}</span></div>
}
