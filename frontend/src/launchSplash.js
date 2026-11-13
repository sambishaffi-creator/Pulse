// The pulsing launch screen lives in index.html so it appears instantly. Once the app is mounted we let it beat for a
// moment (longer when launched as an installed app, where it is the first thing the person sees), then fade it out.
export function dismissLaunchSplash(doc = document, win = window, now = () => performance.now()) {
  const splash = doc.getElementById('sp-splash')
  if (!splash) return false
  const reduced = typeof win.matchMedia === 'function' && win.matchMedia('(prefers-reduced-motion: reduce)').matches
  const installed = (typeof win.matchMedia === 'function' && win.matchMedia('(display-mode: standalone)').matches) || win.navigator?.standalone === true
  const minimum = reduced ? 300 : installed ? 1800 : 700          // ms since the page began loading
  const wait = Math.max(0, minimum - now())
  win.setTimeout(() => {
    splash.classList.add('sp-splash--out')
    win.setTimeout(() => splash.remove(), 450)
  }, wait)
  return true
}
