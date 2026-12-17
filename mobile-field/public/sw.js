const CACHE_NAME = 'vsmtool-mobile-field-v2';

function getScopeUrl() {
  return new URL('./', self.registration.scope);
}

const STATIC_ROOT_FILES = new Set([
  'manifest.webmanifest',
  'icon-vsm.svg',
  'icon-180.png',
  'icon-192.png',
  'icon-512.png',
]);

self.addEventListener('install', (event) => {
  const scopeUrl = getScopeUrl();
  const shellUrls = [
    './',
    './index.html',
    './manifest.webmanifest',
    './icon-vsm.svg',
    './icon-180.png',
    './icon-192.png',
  ].map((rel) => new URL(rel, scopeUrl).href);

  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(shellUrls).catch(() => undefined)),
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key))),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;

  const scopeUrl = getScopeUrl();
  const scopePath = scopeUrl.pathname;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (!url.pathname.startsWith(scopePath)) return;

  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request)
        .then((response) => {
          const clone = response.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(request, clone));
          return response;
        })
        .catch(async () => {
          const cached =
            (await caches.match(request)) ||
            (await caches.match(new URL('./index.html', scopeUrl).href)) ||
            (await caches.match(scopeUrl.href));
          return cached || new Response('离线缓存尚未就绪，请在联网时先打开一次应用。', { status: 503 });
        }),
    );
    return;
  }

  const relPath = url.pathname.slice(scopePath.length);
  if (relPath.startsWith('assets/') || STATIC_ROOT_FILES.has(relPath)) {
    event.respondWith(
      caches.match(request).then((cached) => {
        const networkPromise = fetch(request)
          .then((response) => {
            if (response.ok) {
              const clone = response.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(request, clone));
            }
            return response;
          })
          .catch(() => cached);
        return cached || networkPromise;
      }),
    );
  }
});
