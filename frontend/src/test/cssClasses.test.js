// Guard against the bug that left whole pages unstyled: a page used CSS class names that the stylesheet never
// defined, so those pages showed raw browser controls, no padding and grey default buttons.
import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

const SRC = path.resolve(__dirname, '..')
const CSS = fs.readFileSync(path.join(SRC, 'styles', 'theme.css'), 'utf8')

// Names that are intentionally only markup hooks (no styling needed). Keep this list short and explained.
const HOOKS = new Set(['d', 'quiz-card', 'register-art'])

function walk(dir, out = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) { if (entry.name !== 'test' && entry.name !== 'node_modules') walk(full, out) }
    else if (entry.name.endsWith('.jsx')) out.push(full)
  }
  return out
}

describe('stylesheet completeness', () => {
  it('defines every CSS class that a page or component uses', () => {
    const defined = new Set([...CSS.matchAll(/\.([a-zA-Z_][\w-]*)/g)].map((m) => m[1]))
    const missing = new Map()
    for (const file of walk(SRC)) {
      const source = fs.readFileSync(file, 'utf8')
      for (const m of source.matchAll(/className=(?:"([^"]*)"|\{`([^`]*)`\}|\{'([^']*)'\})/g)) {
        const text = (m[1] || m[2] || m[3] || '').replace(/\$\{[^}]*\}/g, ' ')
        for (const cls of text.split(/\s+/)) {
          if (/^[a-zA-Z_][\w-]*$/.test(cls) && !defined.has(cls) && !HOOKS.has(cls)) {
            missing.set(cls, (missing.get(cls) || new Set()).add(path.basename(file)))
          }
        }
      }
    }
    const report = [...missing].map(([cls, files]) => `${cls} (${[...files].join(', ')})`)
    expect(report, `Undefined CSS classes: ${report.join('; ')}`).toEqual([])
  })

  it('scales fixed text sizes with the Aa accessibility setting', () => {
    const fixed = [...CSS.matchAll(/(?<!calc\()font-size:\s*\d+(?:\.\d+)?px/g)]
    expect(fixed.length).toBe(0)
  })

  it('keeps text buttons and links readable on dark panels (the old navy colour vanished)', () => {
    const rule = (CSS.match(/\.link-button\s*\{[^}]*\}/g) || []).filter((r) => /color\s*:/.test(r))
    expect(rule.length).toBeGreaterThan(0)
    expect(rule[rule.length - 1]).toContain('var(--link)')
    expect(rule[rule.length - 1]).not.toContain('--navy')
  })
})

describe('form accessibility', () => {
  it('connects every label to the field it labels (click-to-focus and screen readers)', () => {
    const unlinked = []
    for (const file of walk(SRC)) {
      const source = fs.readFileSync(file, 'utf8')
      const hits = source.match(/<label(?![^>]*htmlFor)[^>]*>[^<]*<\/label>\s*<(?:input|select|textarea)\b(?![^>]*type=["'](?:checkbox|radio)["'])/g) || []
      if (hits.length) unlinked.push(`${path.basename(file)} (${hits.length})`)
    }
    expect(unlinked, `Labels without htmlFor: ${unlinked.join(', ')}`).toEqual([])
  })
})
