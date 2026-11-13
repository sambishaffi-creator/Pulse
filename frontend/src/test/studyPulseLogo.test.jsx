import React from 'react'
import fs from 'node:fs'
import path from 'node:path'
import { describe, it, expect, afterEach } from 'vitest'
import { render, screen, cleanup } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import StudyPulseLogo from '../components/StudyPulseLogo'

const SRC = path.resolve(__dirname, '..')
const CSS = fs.readFileSync(path.join(SRC, 'styles', 'theme.css'), 'utf8')
const wrap = (ui) => render(<MemoryRouter>{ui}</MemoryRouter>)
afterEach(cleanup)

describe('StudyPulseLogo', () => {
  it('is a link home with an accessible name, and shows the wordmark', () => {
    wrap(<StudyPulseLogo />)
    const link = screen.getByRole('link', { name: 'StudyPulse home' })
    expect(link).toHaveAttribute('href', '/')
    expect(link).toHaveTextContent('StudyPulse')
    expect(link).toHaveClass('sp-logo--md', 'sp-logo--full')
  })

  it('keeps the wordmark in the page for screen readers in the icon-only variant', () => {
    wrap(<StudyPulseLogo variant="icon" size="sm" />)
    const link = screen.getByRole('link', { name: 'StudyPulse home' })
    expect(link).toHaveClass('sp-logo--icon', 'sp-logo--sm')
    expect(link).toHaveTextContent('StudyPulse')                   // visually hidden by CSS, still announced
  })

  it('hides the decorative animated icon from assistive technology and from the tab order', () => {
    wrap(<StudyPulseLogo />)
    const mark = document.querySelector('.sp-logo-mark')
    expect(mark).toHaveAttribute('aria-hidden', 'true')
    expect(mark.querySelector('svg')).toHaveAttribute('focusable', 'false')
    expect(screen.getAllByRole('link')).toHaveLength(1)           // the logo is a single tab stop
  })

  it('draws the same pulse wave, tile and end dot as the original icon', () => {
    wrap(<StudyPulseLogo />)
    const icon = fs.readFileSync(path.resolve(SRC, '..', 'public', 'studypulse-icon.svg'), 'utf8')
    const d = document.querySelector('.sp-wave').getAttribute('d')
    expect(icon).toContain(d)
    expect(document.querySelector('.sp-dot')).toHaveAttribute('cx', '221')
    expect(document.querySelector('svg rect[fill="#07152f"]')).not.toBeNull()
  })

  it('gives every logo on a page its own gradient id (hidden copies must not break the visible one)', () => {
    wrap(<><StudyPulseLogo /><StudyPulseLogo size="sm" /></>)
    const ids = [...document.querySelectorAll('linearGradient[data-role="wave"]')].map((g) => g.id)
    expect(new Set(ids).size).toBe(2)
    const all = [...document.querySelectorAll('[id]')].map((n) => n.id)
    expect(new Set(all).size).toBe(all.length)                      // no id appears twice on the page
    const strokes = [...document.querySelectorAll('.sp-wave:not(.sp-sweep)')].map((p) => p.getAttribute('stroke'))
    expect(strokes).toEqual(ids.map((id) => `url(#${id})`))
  })

  it('is built as stacked 3D layers that scale with the icon, and the wordmark stays flat', () => {
    wrap(<StudyPulseLogo />)
    const layers = document.querySelectorAll('.sp-3d .sp-layer')
    expect(layers.length).toBeGreaterThanOrEqual(10)
    expect(CSS).toMatch(/\.sp-3d,\.sp-wavestack\{[^}]*transform-style:preserve-3d|\.sp-tilt,\.sp-3d,\.sp-wavestack\{[^}]*transform-style:preserve-3d/)
    expect(CSS).toMatch(/translateZ\(calc\(var\(--sp-mark\) \* var\(--z,0\)\)\)/)
    expect(document.querySelector('.sp-logo-text')?.closest('.sp-3d')).toBeNull()   // the text is not inside the 3D rig
    document.querySelectorAll('.sp-layer').forEach((l) => { if (l.tagName === 'svg') expect(l).toHaveAttribute('aria-hidden', 'true') })
  })

  it('leans towards the pointer on mouse, but not on touch or when animation is off', () => {
    wrap(<StudyPulseLogo />)
    const link = screen.getByRole('link', { name: 'StudyPulse home' })
    const tilt = document.querySelector('.sp-tilt')
    link.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, clientX: 200, clientY: 10, pointerType: 'touch' }))
    expect(tilt.dataset.active).toBeUndefined()
    cleanup()
    wrap(<StudyPulseLogo animated={false} />)
    document.querySelector('.sp-logo').dispatchEvent(new PointerEvent('pointermove', { bubbles: true, clientX: 200, clientY: 10, pointerType: 'mouse' }))
    expect(document.querySelector('.sp-tilt').dataset.active).toBeUndefined()
  })

  it('can be non-clickable and can be switched to still', () => {
    wrap(<StudyPulseLogo to={null} animated={false} tagline />)
    expect(screen.queryByRole('link')).toBeNull()
    expect(document.querySelector('.sp-logo')).toHaveClass('sp-logo--still')
    expect(screen.getByText('Adaptive study platform')).toBeInTheDocument()
  })
})

describe('logo styles', () => {
  it('animates only the pulse wave pieces, in a looping keyframe set', () => {
    expect(CSS).toMatch(/@keyframes sp-logo-sweep/)
    expect(CSS).toMatch(/\.sp-sweep\{[^}]*animation:sp-logo-sweep[^}]*infinite/)
    expect(CSS).toMatch(/\.sp-sweep\{[^}]*opacity:0/)               // at rest (no motion) the extra highlight is invisible
  })

  it('turns the motion off for the OS setting, the in-app switch and animated={false}', () => {
    expect(CSS).toMatch(/@media\(prefers-reduced-motion:reduce\)\{\.sp-3d\{animation:none;[^}]*\}\.sp-wavestack,\.sp-sweep,\.sp-ring,\.sp-dot\{animation:none\}/)
    expect(CSS).toMatch(/\[data-reduce-motion=true\] \.sp-3d/)
    expect(CSS).toMatch(/\[data-reduce-motion=true\] \.sp-sweep/)
    expect(CSS).toMatch(/\.sp-logo--still \.sp-sweep/)
  })

  it('is fluid, keeps the icon square, and offers a 44px touch target', () => {
    expect(CSS).toMatch(/--sp-mark:clamp\(/)
    expect(CSS).toMatch(/\.sp-logo-mark\{[^}]*aspect-ratio:1/)
    expect(CSS).toMatch(/\.sp-logo-mark\{[^}]*perspective:/)
    expect(CSS).toMatch(/\.sp-logo\{[^}]*min-height:44px/)
    expect(CSS).toMatch(/@media\(max-width:379px\)\{\.sp-logo--auto \.sp-logo-text/)
  })
})

describe('one logo implementation', () => {
  function walk(dir, out = []) {
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, e.name)
      if (e.isDirectory()) { if (e.name !== 'test') walk(full, out) } else if (e.name.endsWith('.jsx')) out.push(full)
    }
    return out
  }
  it('is not copy-pasted into pages any more', () => {
    const offenders = walk(SRC).filter((f) => !f.endsWith('StudyPulseLogo.jsx')).filter((f) => {
      const s = fs.readFileSync(f, 'utf8')
      return s.includes('studypulse-icon.svg') || s.includes('brand-lockup') || s.includes('Study<span>Pulse</span>')
    }).map((f) => path.basename(f))
    expect(offenders).toEqual([])
  })
})
