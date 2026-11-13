// StudyPulse service worker: offline app shell only.
//
// Design rules (each one fixes a bug in the previous cache-first-everything
// worker):
//  * Only same-origin GETs are ever handled. The API lives on another origin
//    and returns per-user data; it must never be cached here, otherwise
//    dashboards go stale forever and /auth/me can be served to the *next*
//    person who logs in on the same browser.
//  * Never cache anything under /api/, and never cache non-2xx responses.
//  * Navigations are network-first (so a deploy is picked up immediately) and
//    fall back to the cached shell only when offline.
//  * Fingerprinted build assets (/assets/*) are immutable, so cache-first.
//  * Old caches are deleted on activate, so bumping CACHE purges bad state.
const CACHE = 'studypulse-shell-v3';
const APP_SHELL = ['/', '/manifest.json', '/studypulse-icon.svg'];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE).then((c) => c.addAll(APP_SHELL)).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

function store(request, response) {
  if (response && response.ok && response.type === 'basic') {
    const copy = response.clone();
    caches.open(CACHE).then((c) => c.put(request, copy));
  }
  return response;
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return; // never touch API / third-party traffic
  if (url.pathname.startsWith('/api/')) return;

  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request).then((r) => store(new Request('/'), r)).catch(() => caches.match('/'))
    );
    return;
  }

  if (url.pathname.startsWith('/assets/')) {
    event.respondWith(
      caches.match(request).then((hit) => hit || fetch(request).then((r) => store(request, r)))
    );
    return;
  }

  // Everything else same-origin (manifest, icons): network first, cache fallback.
  event.respondWith(fetch(request).then((r) => store(request, r)).catch(() => caches.match(request)));
});
