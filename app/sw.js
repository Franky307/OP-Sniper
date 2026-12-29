// Network first, cache as fallback: always the newest data when online, the last data when offline.
const CACHE = "op-sniper-v18";
const SHELL = ["./", "index.html", "offertext.js", "cardscan.js", "grading.js", "grader.js", "pushseal.js", "manifest.webmanifest", "icon-96.png", "icon-192.png", "badge-96.png",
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

// Push messages from the daily run, the display sniper and failed workflows (Web Push, see opsniper/notify.py).
self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (e) {
    data = { title: "OP Sniper", body: event.data ? event.data.text() : "" };
  }
  event.waitUntil(self.registration.showNotification(data.title || "OP Sniper", {
    body: data.body || "", icon: "icon-192.png?v=3", badge: "badge-96.png", data: { url: data.url || "./" },
  }));
});

// Tap on a message: offers and GitHub links open directly, everything else opens the app.
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = new URL((event.notification.data && event.notification.data.url) || "./", self.registration.scope).href;
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((list) => {
    if (url.startsWith(self.registration.scope)) {
      const open = list.find((c) => c.url.startsWith(self.registration.scope));
      if (open) return open.focus();
    }
    return self.clients.openWindow(url);
  }));
});
