// Network first, cache as fallback: always the newest data when online, the last data when offline.
const CACHE = "op-sniper-v5";
const SHELL = ["./", "index.html", "manifest.webmanifest", "icon-192.png", "icon-512.png", "apple-touch-icon.png",
               "fonts/alfa-slab-one-latin-400-normal.woff2", "fonts/barlow-semi-condensed-latin-400-normal.woff2",
               "fonts/barlow-semi-condensed-latin-600-normal.woff2", "fonts/barlow-semi-condensed-latin-700-normal.woff2"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  // Only the app's own files are cached; pictures from other sites stay in the normal browser cache and
  // GitHub API calls (your list) always go to the network.
  if (url.origin !== location.origin) return;
  const key = url.origin === location.origin ? url.origin + url.pathname : event.request.url;
  event.respondWith(
    fetch(event.request).then((response) => {
      if (response.ok || response.type === "opaque") {
        const copy = response.clone();
        caches.open(CACHE).then((cache) => cache.put(key, copy));
      }
      return response;
    }).catch(() => caches.match(key).then((hit) => hit || caches.match("index.html")))
  );
});
