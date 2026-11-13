import { describe, it, expect } from 'vitest'
import client from '../api/client'

describe('session probe 401 must not redirect public pages', () => {
  it.each(['/', '/register', '/reset-password', '/verify-email'])('stays on %s', async (path) => {
    const assigned = []
    Object.defineProperty(window, 'location', {
      value: { pathname: path, set href(v) { assigned.push(v) }, get href() { return path } },
      writable: true, configurable: true,
    })
    client.defaults.adapter = (config) => Promise.reject({ response: { status: 401, data: {}, config }, config })
    await client.get('/auth/me').catch(() => {})
    expect(assigned).toEqual([])
  })
})
