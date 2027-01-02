const cacheName = 'slowlife-pos-v35';
const assets = ['./', './index.html', './style.css', './app.js', './store.js', './register.js', './scanner.js', './label.js', './stalls.js', './chat.js', './chat.css',
  './fonts/poppins-400.woff2', './fonts/poppins-500.woff2', './fonts/poppins-600.woff2'];
const decoder = './node_modules/@zxing/library/umd/index.min.js';
// The label reader is large and rarely changes: saved the first time it is used, and kept across updates.
const labelCache = 'slowlife-label-reader-7.0.0';
const labelFiles = ['tesseract.js/', 'tesseract.js-core/', '@tesseract.js-data/'].map(path => new URL('./node_modules/' + path, self.location).href);
self.addEventListener('install', event => event.waitUntil((async () => {
  const cache = await caches.open(cacheName);
  await cache.addAll(assets);
  // Keep core billing available even when setup omitted the optional scanner dependency.
  // If it cannot be downloaded now, the copy from the version before is kept.
  await cache.add(decoder).catch(async () => {
    const earlier = await caches.match(decoder);
    if (earlier) await cache.put(decoder, earlier);
  });
  await self.skipWaiting();
})()));
self.addEventListener('activate', event => event.waitUntil((async () => {
  for (const key of await caches.keys()) {
    if (key.startsWith('slowlife-label-reader-') && key !== labelCache) await caches.delete(key);
    if (key.startsWith('slowlife-pos-') && key !== cacheName) await caches.delete(key);
  }
  await self.clients.claim();
})()));
self.addEventListener('fetch', event => {
  const url = new URL(event.request.url);
  const known = [...assets, decoder].some(asset => new URL(asset, self.location).href === url.href);
  const label = labelFiles.some(prefix => url.href.startsWith(prefix));
  if (event.request.method === 'GET' && (known || label)) {
    event.respondWith(caches.open(label ? labelCache : cacheName).then(async cache => {
      const cached = await cache.match(event.request);
      if (cached) return cached;
      const response = await fetch(event.request);
      // A full device must not stop the page itself from loading.
      if (response.ok) await cache.put(event.request, response.clone()).catch(() => {});
      return response;
    }));
  }
});
