import React from 'react'

// Says, next to a risk or readiness figure, what the figure is and is not, and whether StudyPulse has
// been compared with real exam results yet.
export default function HonestyNote({ interpretation, calibration }) {
  if (!interpretation && !calibration) return null
  const insufficient = calibration?.status === 'insufficient_calibration_data'
  return <div className="honesty-note" role="note">
    {interpretation && <p>{interpretation}</p>}
    {calibration?.message && <p><span className={`badge-pill ${insufficient ? 'badge-medium' : 'badge-low'}`}>{insufficient ? 'Not yet calibrated' : 'Compared with real results'}</span> {calibration.message}</p>}
  </div>
}
