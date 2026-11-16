// The pulsing launch screen lives in index.html so it appears instantly. Once the app is mounted we let it beat for a
// moment, then fade it out. The FULL length (about 1.8 s) is for the first launch of an installed app in a session,
// where it is the first thing the person sees, or when ?splash=1 is in the address (for demos). Every other load only
// covers the loading flash (about 0.4 s), so ordinary reloads are not slowed down.
export const FULL_MS = 1800
export const QUICK_MS = 400
export const REDUCED_MS = 300
const SEEN_KEY = 'sp_splash_seen'

export function dismissLaunchSplash(doc = document, win = window, now = () => performance.now()) {
  const splash = doc.getElementById('sp-splash')
  if (!splash) return false
  const media = (q) => typeof win.matchMedia === 'function' && win.matchMedia(q).matches
  const reduced = media('(prefers-reduced-motion: reduce)')
  const installed = media('(display-mode: standalone)') || win.navigator?.standalone === true
  const forced = new URLSearchParams(win.location?.search || '').get('splash') === '1'
  let seen = false
  try { seen = win.sessionStorage?.getItem(SEEN_KEY) === '1'; if (installed) win.sessionStorage?.setItem(SEEN_KEY, '1') } catch { /* storage blocked: treat as first launch */ }
  const full = forced || (installed && !seen)
  const minimum = reduced ? REDUCED_MS : full ? FULL_MS : QUICK_MS          // ms since the page began loading
  const wait = Math.max(0, minimum - now())
  win.setTimeout(() => {
    splash.classList.add('sp-splash--out')
    win.setTimeout(() => splash.remove(), 450)
  }, wait)
  return true
}
