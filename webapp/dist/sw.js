/* Swasthya Sakhi service worker — makes the web app installable and quick to
 * reopen. The app is online-only (OCR, AI summary, avatar are server-side), so:
 *   - /api/*, /r/* (patient report links) and cross-origin calls are never
 *     touched — a report PDF must never land in this cache;
 *   - the page shell is network-first, falling back to the cached copy;
 *   - hashed /assets/* and icons are cache-first.
 */
const CACHE = "sakhi-shell-v2";
const SHELL = ["/", "/sakhi-id.js", "/pwa.js", "/manifest.json", "/icons/icon-192.png", "/avatar-poster.jpg"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL).catch(() => {})).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  const url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== self.location.origin || url.pathname.startsWith("/api/") || url.pathname.startsWith("/r/")) return;
  if (url.pathname.startsWith("/assets/") || url.pathname.startsWith("/icons/")) {
    e.respondWith(caches.match(req).then((hit) => hit || fetch(req).then((res) => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req, copy)); }
      return res;
    })));
    return;
  }
  e.respondWith(fetch(req).then((res) => {
    const html = (res.headers.get("content-type") || "").includes("text/html");
    if (res.ok && ((req.mode === "navigate" && html) || SHELL.includes(url.pathname))) {
      const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req.mode === "navigate" ? "/" : req, copy));
    }
    return res;
  }).catch(() => caches.match(req.mode === "navigate" ? "/" : req)));
});
