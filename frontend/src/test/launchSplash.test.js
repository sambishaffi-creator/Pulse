import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import html from '../../index.html?raw'
import { dismissLaunchSplash } from '../launchSplash.js'

describe('launch screen in index.html', () => {
  it('is plain HTML and CSS (the CSP forbids inline scripts) that paints before any script loads', () => {
    expect(html).toMatch(/<div id="sp-splash"/)
    expect(html.indexOf('id="sp-splash"')).toBeLessThan(html.indexOf('<script type="module"'))
    expect(html.indexOf('id="sp-splash"')).toBeLessThan(html.indexOf('id="root"'))
    expect(html).not.toMatch(/<script(?![^>]*src=)[^>]*>/)
  })

  it('beats like a heart: the wave swells twice per cycle, a signal runs along it and an ECG line runs below', () => {
    const beat = html.match(/@keyframes spl-heartbeat\{([\s\S]*?)\}\}/)[1]
    expect(beat.match(/scale\(1,1\.\d+\)/g)).toEqual(['scale(1,1.24)', 'scale(1,1.12)'])    // lub, then a smaller dub
    expect(beat).not.toMatch(/scale\(1\.\d/)                       // taller, never wider: stays inside the tile
    expect(html).toMatch(/\.spl-wave\{[^}]*animation:spl-heartbeat 1\.3s[^}]*infinite/)
    expect(html).toMatch(/\.spl-signal\{[^}]*animation:spl-signal 1\.3s/)
    expect(html).toMatch(/\.spl-dot\{[^}]*animation:spl-dot 1\.3s/)
    expect(html).toMatch(/\.spl-ecg-run\{[^}]*animation:spl-run 1\.3s/)
  })

  it('keeps the tile and the wordmark still', () => {
    expect(html).not.toMatch(/\.spl-word\{[^}]*animation/)
    expect(html).not.toMatch(/\.spl-icon\{[^}]*animation/)
    expect(html).not.toMatch(/<rect[^>]*class="[^"]*"[^>]*animation/)
  })

  it('uses exactly the same wave and colours as the logo component', () => {
    expect(html).toContain('M26 133h37l18-47 28 96 27-74 18 34h76')
    for (const colour of ['#55d9ff', '#7c5cff', '#b96cff', '#07152f']) expect(html).toContain(colour)
  })

  it('is calm for people who ask for reduced motion, and cannot get stuck forever', () => {
    expect(html).toMatch(/@media\(prefers-reduced-motion:reduce\)\{\.spl-wave,\.spl-glow,\.spl-signal,\.spl-dot,\.spl-ecg-run\{animation:none\}/)
    expect(html).toMatch(/animation:spl-failsafe 0s 25s forwards/)
    expect(html).toMatch(/role="status"/)
  })

  it('is ready for installed-app launch on phones (safe areas, status bar, app title)', () => {
    expect(html).toMatch(/viewport-fit=cover/)
    expect(html).toMatch(/env\(safe-area-inset-top\)/)
    expect(html).toMatch(/apple-mobile-web-app-capable/)
    expect(html).toMatch(/theme-color" content="#07152f"/)
  })
})

describe('dismissLaunchSplash', () => {
  let doc, win, splash, store
  const faded = () => splash.classList.contains('sp-splash--out')
  beforeEach(() => {
    vi.useFakeTimers()
    document.body.innerHTML = '<div id="sp-splash"></div><div id="root"></div>'
    doc = document; splash = document.getElementById('sp-splash'); store = {}
    win = {
      matchMedia: () => ({ matches: false }), navigator: {}, location: { search: '' },
      sessionStorage: { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v } },
      setTimeout: (f, ms) => setTimeout(f, ms),
    }
  })
  afterEach(() => vi.useRealTimers())

  it('does nothing when there is no splash (tests, other pages)', () => {
    document.body.innerHTML = ''
    expect(dismissLaunchSplash(document, win, () => 0)).toBe(false)
  })

  it('an ordinary browser load only covers the loading flash (about 0.4 s), then fades out and is removed', () => {
    expect(dismissLaunchSplash(doc, win, () => 100)).toBe(true)
    vi.advanceTimersByTime(299); expect(faded()).toBe(false)
    vi.advanceTimersByTime(2); expect(faded()).toBe(true)
    vi.advanceTimersByTime(450); expect(document.getElementById('sp-splash')).toBeNull()
  })

  it('the first launch of an installed app in a session gets the full heartbeat (about 1.8 s)', () => {
    win.matchMedia = (q) => ({ matches: q.includes('standalone') })
    dismissLaunchSplash(doc, win, () => 100)
    vi.advanceTimersByTime(1600); expect(faded()).toBe(false)
    vi.advanceTimersByTime(200); expect(faded()).toBe(true)
    expect(store.sp_splash_seen).toBe('1')
  })

  it('a second load of the installed app in the same session is quick', () => {
    win.matchMedia = (q) => ({ matches: q.includes('standalone') })
    store.sp_splash_seen = '1'
    dismissLaunchSplash(doc, win, () => 100)
    vi.advanceTimersByTime(301); expect(faded()).toBe(true)
  })

  it('treats iOS home-screen launches as installed', () => {
    win.navigator = { standalone: true }
    dismissLaunchSplash(doc, win, () => 100)
    vi.advanceTimersByTime(1000); expect(faded()).toBe(false)
  })

  it('?splash=1 forces the full splash even in a normal browser and after it was seen (for demos)', () => {
    win.location = { search: '?splash=1' }; store.sp_splash_seen = '1'
    dismissLaunchSplash(doc, win, () => 100)
    vi.advanceTimersByTime(1600); expect(faded()).toBe(false)
    vi.advanceTimersByTime(200); expect(faded()).toBe(true)
    win.location = { search: '?splash=0' }
  })

  it('is short for reduced motion, even when forced', () => {
    win.matchMedia = (q) => ({ matches: q.includes('reduced-motion') }); win.location = { search: '?splash=1' }
    dismissLaunchSplash(doc, win, () => 0)
    vi.advanceTimersByTime(301); expect(faded()).toBe(true)
  })

  it('never waits if the page was already slow to load', () => {
    win.matchMedia = (q) => ({ matches: q.includes('standalone') })
    dismissLaunchSplash(doc, win, () => 5000)
    vi.advanceTimersByTime(1); expect(faded()).toBe(true)
  })

  it('still works when storage is blocked (private browsing): treated as a first launch', () => {
    win.matchMedia = (q) => ({ matches: q.includes('standalone') })
    win.sessionStorage = { getItem: () => { throw new Error('blocked') }, setItem: () => { throw new Error('blocked') } }
    expect(dismissLaunchSplash(doc, win, () => 100)).toBe(true)
    vi.advanceTimersByTime(1000); expect(faded()).toBe(false)
  })
})
