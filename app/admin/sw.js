// Keeps the app itself available offline. Orders, prices and customer details are never stored on the device.
const C = 'app-11', F = ['/', '/app.css', '/app.js', '/stats.js', '/returns.js', '/sound.js', '/icon-192.png', '/font/Inter.woff2', '/font/SlabFacett.woff2', '/img/seal.png'];
self.addEventListener('install', e => e.waitUntil(caches.open(C).then(c => c.addAll(F)).then(() => self.skipWaiting())));
self.addEventListener('activate', e => e.waitUntil(caches.keys().then(k => Promise.all(k.filter(x => x !== C).map(x => caches.delete(x)))).then(() => self.clients.claim())));
self.addEventListener('fetch', e => { const u = new URL(e.request.url); if (e.request.method !== 'GET' || u.origin !== location.origin || !F.includes(u.pathname)) return; e.respondWith(fetch(e.request).then(r => { if (r.ok) { const c = r.clone(); caches.open(C).then(x => x.put(e.request, c)); } return r; }).catch(() => caches.match(e.request))); });
