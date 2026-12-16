// Service worker for the phone site. Caches the app SHELL only -- HTML, CSS,
// JS, icons, fonts -- so the app opens instantly and installs. Paper data
// (feed.json) and every /api/ response always go to the network: they sit
// behind Cloudflare Access, and a cached copy would outlive a signed-out
// session on a shared or lost phone.
const SHELL = "qd-m-shell-v7";
const FILES = [
  "/m/", "/m/app.css", "/m/answer.js", "/m/outside.js", "/m/app.js", "/m/manifest.webmanifest",
  "/m/icon-180.png", "/m/icon-192.png", "/m/icon-512.png",
  "/fonts/newsreader-400.woff2", "/fonts/newsreader-600.woff2", "/fonts/newsreader-400-italic.woff2",
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(SHELL)
    .then((c) => c.addAll(FILES.map((f) => new Request(f, { credentials: "same-origin" }))))
    .catch(() => {})   // a login redirect mid-install must not wedge the worker
    .then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((ks) => Promise.all(ks.filter((k) => k !== SHELL).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin) return;
  const path = u.pathname === "/m/index.html" ? "/m/" : u.pathname;
  if (!FILES.includes(path)) return;            // feed.json, /api/*: network only
  // network first, so a deploy shows up on the next open; the cache answers
  // only when offline. A redirect (expired Access session) is not cached.
  e.respondWith(fetch(e.request).then((r) => {
    if (r.ok && r.type === "basic" && !r.redirected) {
      const copy = r.clone();
      caches.open(SHELL).then((c) => c.put(path, copy));
    }
    return r;
  }).catch(() => caches.match(path).then((m) => m || Response.error())));
});
