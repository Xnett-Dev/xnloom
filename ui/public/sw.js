// The service worker of the installed web app. It keeps only the pages' own files (the app shell), so xnloom opens at once
// and says that the harness does not answer when the phone is away from it. It never keeps what the harness answers, never a
// request that carries a token, and never anything from another site.
const scope = new URL(self.registration.scope)
const prefix = 'xnloom-shell:' + encodeURIComponent(scope.pathname) + ':'
const SHELL = prefix + 'v2'

self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', event => event.waitUntil((async () => {
  for (const name of await caches.keys()) if (name.startsWith(prefix) && name !== SHELL) await caches.delete(name)
  await self.clients.claim()
})()))

/** A file of the app shell: this site, inside the app's folder, not the harness's protocol, no token. */
function shell(request) {
  const url = new URL(request.url)
  if (request.method !== 'GET' || url.origin !== scope.origin || !url.pathname.startsWith(scope.pathname)) return false
  const rest = url.pathname.slice(scope.pathname.length)
  return !rest.startsWith('harness/') && !rest.startsWith('connect/') && !request.headers.has('authorization') && !url.search
}

self.addEventListener('fetch', event => {
  const request = event.request
  if (!shell(request)) return             // the browser does what it always does
  const url = new URL(request.url)
  const kept = request.mode === 'navigate' ? new Request(scope.href) : request     // one page for every address of the app
  if (url.pathname.includes('/assets/')) {
    // Built files have their content in their names and never change: from the cache when they are there.
    event.respondWith(caches.match(request, { cacheName: SHELL }).then(found => found || fetch(request).then(answer => keep(request, answer))))
  } else {
    // The page and the icons: the server's newest when it answers, else the kept copy.
    event.respondWith(fetch(request).then(answer => keep(kept, answer), () => caches.match(kept, { cacheName: SHELL }).then(found => found || Response.error())))
  }
})

function keep(request, answer) {
  if (answer.ok && answer.type === 'basic') {
    const copy = answer.clone()
    caches.open(SHELL).then(cache => cache.put(request, copy))
  }
  return answer
}
