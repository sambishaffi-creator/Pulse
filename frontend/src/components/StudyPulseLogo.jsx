import React, { useId } from 'react'
import { Link } from 'react-router-dom'

// The StudyPulse pulse-wave. Same shape, colours and navy tile as /public/studypulse-icon.svg (which stays as the
// static favicon / app icon); it is drawn here as stacked layers so the browser can give it real depth.
// The tile is STILL. Only the wave moves: it beats like a heart (see "THE HEARTBEAT" in theme.css).
const WAVE = 'M26 133h37l18-47 28 96 27-74 18 34h76'

// Depth, as a fraction of the icon's size (so the 3D scales with the logo at every screen size).
// The wave is extruded: copies of it, darkening towards the tile, stand between the tile and the bright top face.
const TILE_SLAB = [-0.02, -0.04, -0.06]
const WAVE_DEPTH = [
  { z: 0.045, color: '#2b1c7a' },
  { z: 0.06, color: '#3a24a0' },
  { z: 0.075, color: '#4a2fc4' },
  { z: 0.09, color: '#5b3ee0' },
  { z: 0.105, color: '#6a4cf2' },
]
const z = (v) => ({ '--z': v })

/**
 * The one place the StudyPulse logo is drawn.
 *
 * variant  "full"  icon + wordmark
 *          "icon"  icon only (the wordmark stays in the page for screen readers)
 *          "auto"  full, but icon only on very narrow screens (see .sp-logo--auto in theme.css)
 * size     "sm" | "md" | "lg"  (all sizes are fluid, they scale with the screen)
 * tagline  show "Adaptive study platform" under the wordmark (sidebar)
 * animated false = the wave does not beat. The beat is also switched off by the operating system's "reduce motion"
 *          setting and by StudyPulse's own Accessibility > Reduce motion switch.
 * to       link target; pass null for a plain, non-clickable logo
 */
export default function StudyPulseLogo({ to = '/', variant = 'full', size = 'md', tagline = false, animated = true, className = '' }) {
  const gid = `sp-grad-${useId().replace(/[^a-zA-Z0-9]/g, '')}`   // unique per logo on the page
  const classes = ['sp-logo', `sp-logo--${size}`, `sp-logo--${variant}`, animated ? '' : 'sp-logo--still', className].filter(Boolean).join(' ')

  const svgProps = { viewBox: '0 0 256 256', focusable: 'false', 'aria-hidden': 'true' }

  const content = (
    <>
      <span className="sp-logo-mark" aria-hidden="true">
        <span className="sp-tilt">
          <span className="sp-3d">
            {/* the tile is a slab with real thickness */}
            {TILE_SLAB.map((depth) => (
              <svg key={depth} className="sp-layer" style={z(depth)} {...svgProps}><rect width="256" height="256" rx="56" fill="#030b1c" /></svg>
            ))}
            <svg className="sp-layer" style={z(0)} {...svgProps}>
              <defs>
                <linearGradient id={gid} data-role="wave" x1="0" x2="1">
                  <stop stopColor="#55d9ff" />
                  <stop offset=".55" stopColor="#7c5cff" />
                  <stop offset="1" stopColor="#b96cff" />
                </linearGradient>
                <radialGradient id={`${gid}-sheen`} cx=".24" cy=".12" r=".9">
                  <stop stopColor="#55d9ff" stopOpacity=".34" />
                  <stop offset=".45" stopColor="#7c5cff" stopOpacity=".1" />
                  <stop offset="1" stopColor="#7c5cff" stopOpacity="0" />
                </radialGradient>
                <linearGradient id={`${gid}-shade`} x1="0" y1="0" x2="0" y2="1">
                  <stop offset=".55" stopColor="#000" stopOpacity="0" />
                  <stop offset="1" stopColor="#000" stopOpacity=".38" />
                </linearGradient>
                <linearGradient id={`${gid}-rim`} x1="0" y1="0" x2="1" y2="1">
                  <stop stopColor="#fff" stopOpacity=".55" />
                  <stop offset=".4" stopColor="#fff" stopOpacity="0" />
                  <stop offset="1" stopColor="#b96cff" stopOpacity=".55" />
                </linearGradient>
                <radialGradient id={`${gid}-ball`} cx=".35" cy=".3" r=".75">
                  <stop stopColor="#fff" />
                  <stop offset=".35" stopColor="#d9b8ff" />
                  <stop offset="1" stopColor="#7b3fe0" />
                </radialGradient>
              </defs>
              <rect width="256" height="256" rx="56" fill="#07152f" />
              <rect width="256" height="256" rx="56" fill={`url(#${gid}-sheen)`} />
              <rect width="256" height="256" rx="56" fill={`url(#${gid}-shade)`} />
              <rect x="2" y="2" width="252" height="252" rx="54" fill="none" stroke={`url(#${gid}-rim)`} strokeWidth="4" />
            </svg>

            {/* the wave's shadow falls on the tile, which is what makes it look like it floats */}
            <svg className="sp-layer sp-wave-shadow" style={z(0.005)} {...svgProps}>
              <path className="sp-shadow-path" d={WAVE} transform="translate(7 15)" stroke="#000" strokeOpacity=".55" strokeWidth="15" />
            </svg>

            <span className="sp-wavestack">
              {WAVE_DEPTH.map((layer) => (
                <svg key={layer.z} className="sp-layer" style={z(layer.z)} {...svgProps}>
                  <path className="sp-depth" d={WAVE} stroke={layer.color} strokeWidth="15" />
                </svg>
              ))}
              {/* the bright top face: the permanent logo, always visible with or without motion */}
              <svg className="sp-layer" style={z(0.12)} {...svgProps}>
                <path className="sp-wave" d={WAVE} stroke={`url(#${gid})`} strokeWidth="15" />
                <path className="sp-spec" d={WAVE} transform="translate(-2 -3.2)" stroke="#fff" strokeWidth="3.2" />
              </svg>
              {/* a short bright segment that travels along the wave (hidden when motion is off) */}
              <svg className="sp-layer sp-spark" style={z(0.128)} {...svgProps}>
                <path className="sp-wave sp-sweep" d={WAVE} pathLength="100" stroke="#eaf8ff" strokeWidth="8" />
              </svg>
              <svg className="sp-layer" style={z(0.15)} {...svgProps}>
                <circle className="sp-ring" cx="221" cy="142" r="7" fill="none" stroke="#b96cff" strokeWidth="3" />
                <circle className="sp-dot" cx="221" cy="142" r="9" fill={`url(#${gid}-ball)`} />
              </svg>
            </span>
          </span>
        </span>
      </span>
      <span className="sp-logo-text">
        <span className="sp-logo-word">Study<span>Pulse</span></span>
        {tagline && <small className="sp-logo-tagline">Adaptive study platform</small>}
      </span>
    </>
  )

  if (to === null) return <span className={classes}>{content}</span>
  return <Link to={to} className={classes} aria-label="StudyPulse home">{content}</Link>
}
