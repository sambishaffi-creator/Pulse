import React from 'react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'

// Backend calls are mocked. Anything not listed resolves with an "empty
// account" payload, so this checks each page survives having no data.
const users = {
  student: { id: 1, name: 'Sam Student', email: 's@x.com', role: 'student', email_verified: true },
  admin: { id: 2, name: 'Ada Admin', email: 'a@x.com', role: 'admin', email_verified: true },
  superadmin: { id: 3, name: 'Root', email: 'r@x.com', role: 'superadmin', email_verified: true },
}
let currentRole = null
const calls = []

vi.mock('../api/client', () => {
  const respond = (method, url) => {
    calls.push(`${method} ${url}`)
    if (url === '/auth/me') {
      return currentRole
        ? Promise.resolve({ data: { user: users[currentRole] } })
        : Promise.reject({ response: { status: 401, data: {} } })
    }
    if (url === '/superadmin/maintenance') {
      return Promise.resolve({ data: { level: 'off', message: '', features: {} } })
    }
    // Realistic empty state: every top-level key the page asks for is an
    // empty list, like a brand-new account gets from the real API.
    const empty = new Proxy({}, { get: (_t, key) => (typeof key === 'string' && key !== 'then' ? [] : undefined) })
    return Promise.resolve({ data: empty })
  }
  return {
    default: {
      get: (url) => respond('GET', url),
      post: (url) => respond('POST', url),
      put: (url) => respond('PUT', url),
      patch: (url) => respond('PATCH', url),
      delete: (url) => respond('DELETE', url),
    },
    API_URL: 'http://test/api',
  }
})

import App from '../App.jsx'

async function mount(path, role) {
  currentRole = role
  if (role) localStorage.setItem('sp_user', JSON.stringify(users[role]))
  window.history.pushState({}, '', path)
  const errors = []
  const onError = (e) => errors.push(e.error || e.message)
  window.addEventListener('error', onError)
  const view = render(<App />)
  // Let effects and the mocked requests settle.
  await waitFor(() => expect(document.body.textContent.length).toBeGreaterThan(0))
  await new Promise((r) => setTimeout(r, 30))
  window.removeEventListener('error', onError)
  return { view, errors }
}

beforeEach(() => { calls.length = 0 })

describe('public pages render', () => {
  it.each([
    ['/', /study/i],
    ['/login', /log ?in|sign ?in/i],
    ['/register', /register|create|sign ?up/i],
    ['/forgot-password', /password/i],
  ])('%s', async (path, text) => {
    const { errors } = await mount(path, null)
    expect(errors).toEqual([])
    expect(document.body.textContent).toMatch(text)
  })
})

describe('route guards', () => {
  it('sends anonymous users from a protected page to /login', async () => {
    await mount('/semesters', null)
    await waitFor(() => expect(window.location.pathname).toBe('/login'))
  })

  it('keeps students out of admin pages', async () => {
    await mount('/admin', 'student')
    await waitFor(() => expect(window.location.pathname).toBe('/'))
  })

  it('keeps admins out of superadmin pages', async () => {
    await mount('/superadmin/users', 'admin')
    await waitFor(() => expect(window.location.pathname).toBe('/'))
  })
})

const studentPages = ['/', '/profile', '/notifications', '/semesters', '/units', '/timetable', '/availability',
  '/analytics', '/reports', '/issues', '/payments', '/intelligence', '/topics/1/notes', '/topics/1/quiz',
  '/schedule/1/session']
const adminPages = ['/admin', '/admin/students']
const superPages = ['/superadmin', '/superadmin/users', '/superadmin/audit', '/superadmin/monitor', '/superadmin/maintenance']

describe('authenticated pages mount with empty backend data without crashing', () => {
  it.each(studentPages)('student %s', async (path) => {
    const { errors } = await mount(path, 'student')
    expect(errors).toEqual([])
    expect(document.body.textContent).not.toMatch(/something went wrong/i)
  })
  it.each(adminPages)('admin %s', async (path) => {
    const { errors } = await mount(path, 'admin')
    expect(errors).toEqual([])
  })
  it.each(superPages)('superadmin %s', async (path) => {
    const { errors } = await mount(path, 'superadmin')
    expect(errors).toEqual([])
  })
})

describe('malformed API payloads', () => {
  it('a notifications response without the expected key does not blank the app', async () => {
    const client = (await import('../api/client')).default
    const original = client.get
    client.get = (url) => (url === '/notifications' ? Promise.resolve({ data: {} }) : original(url))
    try {
      const { errors } = await mount('/', 'student')
      expect(errors).toEqual([])
      expect(document.body.textContent).not.toMatch(/something went wrong/i)
    } finally {
      client.get = original
    }
  })
})
