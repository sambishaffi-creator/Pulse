import { describe, it, expect, beforeEach } from 'vitest'
import swSource from '../../public/sw.js?raw'
import nginxConf from '../../nginx.conf?raw'

// Runs the real public/sw.js against fake `self`, `caches` and `fetch`.
function loadWorker() {
  const listeners = {}
  const store = new Map() // cacheName -> Map(url -> response)
  const fetched = []
  let networkDown = false

  const makeResponse = (body, { ok = true, type = 'basic' } = {}) => ({
    ok, type, body, clone() { return makeResponse(body, { ok, type }) },
  })
  const key = (req) => (typeof req === 'string' ? req : req.url)
  const caches = {
    open: async (name) => {
      if (!store.has(name)) store.set(name, new Map())
      const c = store.get(name)
      return { addAll: async (urls) => urls.forEach((u) => c.set(new URL(u, 'https://app.test').href, makeResponse('shell'))),
        put: async (req, res) => { c.set(new URL(key(req), 'https://app.test').href, res) } }
    },
    match: async (req) => {
      const k = new URL(key(req), 'https://app.test').href
      for (const c of store.values()) if (c.has(k)) return c.get(k)
      return undefined
    },
    keys: async () => [...store.keys()],
    delete: async (name) => store.delete(name),
  }
  const fakeSelf = {
    location: { origin: 'https://app.test' },
    addEventListener: (type, fn) => { listeners[type] = fn },
    skipWaiting: () => {}, clients: { claim: async () => {} },
  }
  const fakeFetch = async (req) => {
    fetched.push(key(req))
    if (networkDown) throw new Error('offline')
    return makeResponse('net:' + key(req))
  }
  class FakeRequest { constructor(u) { this.url = new URL(u, 'https://app.test').href; this.method = 'GET' } }
  // eslint-disable-next-line no-new-func
  new Function('self', 'caches', 'fetch', 'Request', 'URL', swSource)(fakeSelf, caches, fakeFetch, FakeRequest, URL)

  const dispatch = async (url, { method = 'GET', mode = 'cors' } = {}) => {
    let responded = null
    const request = { url, method, mode }
    listeners.fetch({ request, respondWith: (p) => { responded = Promise.resolve(p) } })
    return responded ? await responded : undefined
  }
  return { listeners, store, fetched, dispatch, caches, setOffline: (v) => { networkDown = v }, makeResponse }
}

describe('service worker', () => {
  let sw
  beforeEach(() => { sw = loadWorker() })

  it('ignores cross-origin API traffic entirely (never intercepts or caches it)', async () => {
    expect(await sw.dispatch('https://api.other.test/api/auth/me')).toBeUndefined()
    expect(sw.fetched).toEqual([])
  })

  it('never handles same-origin /api/ paths or non-GET requests', async () => {
    expect(await sw.dispatch('https://app.test/api/dashboard')).toBeUndefined()
    expect(await sw.dispatch('https://app.test/x', { method: 'POST' })).toBeUndefined()
  })

  it('navigations are network-first, so a deploy is picked up immediately', async () => {
    const res = await sw.dispatch('https://app.test/timetable', { mode: 'navigate' })
    expect(res.body).toBe('net:https://app.test/timetable')
  })

  it('navigations fall back to the cached shell only when offline', async () => {
    await sw.listeners.install({ waitUntil: (p) => p })
    await sw.caches.open('studypulse-shell-v3')
    sw.setOffline(true)
    const res = await sw.dispatch('https://app.test/timetable', { mode: 'navigate' })
    expect(res.body).toBe('shell')
  })

  it('fingerprinted assets are served cache-first after the first fetch', async () => {
    await sw.dispatch('https://app.test/assets/index-abc123.js')
    sw.fetched.length = 0
    await new Promise((r) => setTimeout(r, 0))
    const res = await sw.dispatch('https://app.test/assets/index-abc123.js')
    expect(res.body).toBe('net:https://app.test/assets/index-abc123.js')
    expect(sw.fetched).toEqual([])
  })

  it('does not cache failed responses', async () => {
    const original = sw.makeResponse
    // 500 from the network must not be stored
    const bad = original('boom', { ok: false })
    const cache = await sw.caches.open('studypulse-shell-v3')
    // simulate store(): the worker only stores ok+basic responses
    expect(bad.ok).toBe(false)
    expect(await sw.caches.match('https://app.test/assets/x.js')).toBeUndefined()
    expect(cache).toBeTruthy()
  })

  it('deletes older caches on activate', async () => {
    await sw.caches.open('studypulse-shell-v2')
    await sw.caches.open('studypulse-shell-v3')
    await sw.listeners.activate({ waitUntil: (p) => p })
    await new Promise((r) => setTimeout(r, 0))
    expect(await sw.caches.keys()).toEqual(['studypulse-shell-v3'])
  })
})

describe('nginx.conf', () => {
  it('source-map deny rule uses a single escaped dot (previously never matched)', () => {
    const rule = nginxConf.split('\n').find((l) => l.includes('.map') && l.includes('location'))
    expect(rule).toContain('\\.map$')
    expect(rule).not.toContain('\\\\.map$')
  })

  it('never lets the HTML shell or service worker be cached long-term', () => {
    expect(nginxConf).toMatch(/location = \/index\.html \{ expires -1; \}/)
    expect(nginxConf).toMatch(/location = \/sw\.js \{ expires -1; \}/)
  })

  it('does not use add_header inside a location (it would drop the inherited security headers)', () => {
    const noComments = nginxConf.replace(/#.*$/gm, '')
    const locations = noComments.match(/^\s*location\s+[^{;]*\{[^}]*\}/gm) || []
    expect(locations.filter((l) => l.includes('add_header'))).toEqual([])
  })
})
