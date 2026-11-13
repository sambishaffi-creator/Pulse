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
  let doc, win, splash
  beforeEach(() => {
    vi.useFakeTimers()
    document.body.innerHTML = '<div id="sp-splash"></div><div id="root"></div>'
    doc = document; splash = document.getElementById('sp-splash')
    win = { matchMedia: () => ({ matches: false }), navigator: {}, setTimeout: (f, ms) => setTimeout(f, ms) }
  })
  afterEach(() => vi.useRealTimers())

  it('does nothing when there is no splash (tests, other pages)', () => {
    document.body.innerHTML = ''
    expect(dismissLaunchSplash(document, win, () => 0)).toBe(false)
  })

  it('lets a normal browser visit beat for about 0.7 s, then fades out and removes it', () => {
    expect(dismissLaunchSplash(doc, win, () => 100)).toBe(true)
    vi.advanceTimersByTime(599); expect(splash.classList.contains('sp-splash--out')).toBe(false)
    vi.advanceTimersByTime(2); expect(splash.classList.contains('sp-splash--out')).toBe(true)
    vi.advanceTimersByTime(450); expect(document.getElementById('sp-splash')).toBeNull()
  })

  it('lets an installed app beat longer, because it is the first thing the person sees', () => {
    win.matchMedia = (q) => ({ matches: q.includes('standalone') })
    dismissLaunchSplash(doc, win, () => 100)
    vi.advanceTimersByTime(1600); expect(splash.classList.contains('sp-splash--out')).toBe(false)
    vi.advanceTimersByTime(200); expect(splash.classList.contains('sp-splash--out')).toBe(true)
  })

  it('treats iOS home-screen launches as installed', () => {
    win.navigator = { standalone: true }
    dismissLaunchSplash(doc, win, () => 100)
    vi.advanceTimersByTime(1000); expect(splash.classList.contains('sp-splash--out')).toBe(false)
  })

  it('is quick for reduced motion, and never waits if the page was already slow to load', () => {
    win.matchMedia = (q) => ({ matches: q.includes('reduced-motion') })
    dismissLaunchSplash(doc, win, () => 0)
    vi.advanceTimersByTime(301); expect(splash.classList.contains('sp-splash--out')).toBe(true)
    document.body.innerHTML = '<div id="sp-splash"></div>'
    const late = document.getElementById('sp-splash'); win.matchMedia = () => ({ matches: false })
    dismissLaunchSplash(document, win, () => 5000)
    vi.advanceTimersByTime(1); expect(late.classList.contains('sp-splash--out')).toBe(true)
  })
})
