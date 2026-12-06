// Minimal service worker: makes the dashboard installable and shows a clear
// message when the Termux service is not running, instead of a browser error.
const SHELL = "axpert-shell-v1";
self.addEventListener("install", e => {
  e.waitUntil(caches.open(SHELL).then(c => c.addAll(["/", "/app/icon-192.png"])));
  self.skipWaiting();
});
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (url.pathname.startsWith("/api/")) return; // live data always goes to the network
  e.respondWith(
    fetch(e.request)
      .then(r => { if (e.request.method === "GET" && r.ok) caches.open(SHELL).then(c => c.put(e.request, r.clone())); return r; })
      .catch(() => caches.match(e.request))
  );
});
