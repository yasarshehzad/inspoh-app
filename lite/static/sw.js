// Minimal service worker for installability. It caches nothing:
// Inspoh Lite is always served fresh from this Mac.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
