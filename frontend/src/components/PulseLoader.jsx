import React from 'react'

// A heartbeat line that draws itself, with a bright head running along it. Used inside the shared Spinner so every
// loading state in the app shows a pulse. Same wave shape as the logo. Motion stops for reduced-motion users.
const LINE = 'M2 18h30l7-12 9 24 8-18 6 6h56'

export default function PulseLoader({ size = 96 }) {
  return <svg className="pulse-loader" viewBox="0 0 120 36" width={size} height={size * 0.3} aria-hidden="true" focusable="false">
    <path className="pulse-loader-base" d={LINE} pathLength="100" />
    <path className="pulse-loader-run" d={LINE} pathLength="100" />
  </svg>
}
