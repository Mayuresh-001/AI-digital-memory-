/**
 * Safe Service Worker for AI Digital Memory for Students (PWA)
 * --------------------------------------------------------------
 * - Network-first for HTML, CSS, and JS so updates deploy immediately.
 * - Cache-first for app icons and static image posters.
 * - NEVER caches /api/* requests, Authorization headers, video range requests,
 *   or non-GET requests to protect private student workspaces & Google OAuth.
 */

const CACHE_NAME = "adm-pwa-v1";
const STATIC_ASSETS = [
  "./static/media/icon-192.png",
  "./static/media/icon-512.png",
  "./static/media/icon-maskable-512.png",
  "./static/media/apple-touch-icon.png",
  "./static/media/demo-walkthrough-poster.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) =>
      cache.addAll(STATIC_ASSETS).catch(() => {})
    )
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))
      )
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  if (req.headers.has("authorization")) return;

  const url = new URL(req.url);
  // Only handle same-origin static assets; never intercept API, OAuth, or external CDNs
  if (url.origin !== self.location.origin) return;
  if (url.pathname.includes("/api/") || url.pathname.endsWith(".mp4")) return;

  // Cache-first for icons and poster images
  if (/\.(png|jpg|jpeg|webp|svg|ico)$/i.test(url.pathname)) {
    event.respondWith(
      caches.match(req).then((cached) => {
        if (cached) return cached;
        return fetch(req).then((resp) => {
          if (resp && resp.status === 200) {
            const copy = resp.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
          }
          return resp;
        });
      })
    );
    return;
  }

  // Network-first for HTML/CSS/JS/manifest so fixes propagate immediately
  event.respondWith(
    fetch(req)
      .then((resp) => {
        if (resp && resp.status === 200) {
          const copy = resp.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
        }
        return resp;
      })
      .catch(() => caches.match(req))
  );
});
