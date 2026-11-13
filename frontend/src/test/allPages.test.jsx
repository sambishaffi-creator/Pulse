import React from 'react'
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, waitFor, cleanup } from '@testing-library/react'
import appSource from '../App.jsx?raw'

// Every page route is read from App.jsx itself, so a page added later is covered automatically.
const users = {
  student: { id: 1, name: 'Sam Student', email: 's@x.com', role: 'student', email_verified: true },
  admin: { id: 2, name: 'Ada Admin', email: 'a@x.com', role: 'admin', email_verified: true },
  superadmin: { id: 3, name: 'Root', email: 'r@x.com', role: 'superadmin', email_verified: true },
}
let currentRole = 'student'
let failing = false

vi.mock('../api/client', () => {
  const respond = (method, url) => {
    if (url === '/auth/me') return Promise.resolve({ data: { user: users[currentRole] } })
    if (failing) return Promise.reject({ response: { status: 500, data: { error: 'Server exploded' } }, message: 'Request failed' })
    if (url === '/superadmin/maintenance') return Promise.resolve({ data: { level: 'off', message: '', features: {} } })
    const empty = new Proxy({}, { get: (_t, key) => (typeof key === 'string' && key !== 'then' ? [] : undefined) })
    return Promise.resolve({ data: empty })
  }
  return { default: { get: (u) => respond('GET', u), post: (u) => respond('POST', u), put: (u) => respond('PUT', u),
    patch: (u) => respond('PATCH', u), delete: (u) => respond('DELETE', u) }, API_URL: '/api' }
})

import App from '../App.jsx'

const routes = []
for (const m of appSource.matchAll(/<Route path="([^"]+)" element=\{<ProtectedRoute roles=\{\[([^\]]*)\]\}/g)) {
  const roles = [...m[2].matchAll(/'([a-z]+)'/g)].map((x) => x[1])
  routes.push({ path: m[1].replace(/:[A-Za-z]+/g, '1'), role: roles.includes('student') ? 'student' : roles.includes('admin') ? 'admin' : 'superadmin' })
}

beforeEach(() => { localStorage.clear() })
afterEach(() => cleanup())

async function mount({ path, role }) {
  currentRole = role
  localStorage.setItem('sp_user', JSON.stringify(users[role]))
  window.history.pushState({}, '', path)
  const errors = []
  const onError = (e) => errors.push(e.error || e.message)
  window.addEventListener('error', onError)
  render(<App />)
  await waitFor(() => expect(document.body.textContent.length).toBeGreaterThan(0))
  await new Promise((r) => setTimeout(r, 40))
  window.removeEventListener('error', onError)
  return errors
}

describe('route discovery', () => {
  it('finds the application pages', () => { expect(routes.length).toBeGreaterThanOrEqual(30) })
})

describe('every page copes with an empty account', () => {
  it.each(routes.map((r) => [`${r.role} ${r.path}`, r]))('%s', async (_n, r) => {
    failing = false
    expect(await mount(r)).toEqual([])
    expect(document.body.textContent).not.toMatch(/something went wrong/i)
  })
})

describe('every page copes with the server failing', () => {
  // A failed request must never blank the page or raise an unhandled error (Vitest fails the run on those).
  it.each(routes.map((r) => [`${r.role} ${r.path}`, r]))('%s', async (_n, r) => {
    failing = true
    expect(await mount(r)).toEqual([])
    expect(document.body.textContent).not.toMatch(/something went wrong/i)
    expect(document.body.textContent.trim().length).toBeGreaterThan(10)
    failing = false
  })
})
