// QNAP Monitoring service worker. It makes the panel installable as an app and
// opens it faster: interface files are cached, data never is. Everything under
// /api (live data, sign-in, wallpapers) always goes to the panel.
// Raise the number whenever cached files such as the manifest or icons change.
const SHELL = 'qm-shell-v2'
const START = ['/', '/manifest.webmanifest', '/icon.svg', '/icon-192.png']

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(SHELL).then((cache) => cache.addAll(START)).then(() => self.skipWaiting()))
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== SHELL).map((key) => caches.delete(key))))
      .then(() => self.clients.claim()),
  )
})

async function fromCacheFirst(request) {
  const cached = await caches.match(request)
  if (cached) return cached
  const response = await fetch(request)
  if (response.ok) (await caches.open(SHELL)).put(request, response.clone())
  return response
}

// Pages always try the panel first, so a new version shows at once; the
// cached page is only for when the panel cannot be reached.
async function pageFromNetworkFirst(request) {
  try {
    const response = await fetch(request)
    if (response.ok && (response.headers.get('content-type') || '').includes('text/html')) {
      (await caches.open(SHELL)).put('/', response.clone())
    }
    return response
  } catch (error) {
    const cached = await caches.match('/')
    if (cached) return cached
    throw error
  }
}

self.addEventListener('fetch', (event) => {
  const request = event.request
  if (request.method !== 'GET') return
  const url = new URL(request.url)
  if (url.origin !== self.location.origin || url.pathname.startsWith('/api/')) return
  if (request.mode === 'navigate') {
    event.respondWith(pageFromNetworkFirst(request))
  } else if (url.pathname.startsWith('/assets/') || /\.(png|svg|webmanifest)$/.test(url.pathname)) {
    // Built files have content hashes in their names, so a cached copy is never stale.
    event.respondWith(fromCacheFirst(request))
  }
})
