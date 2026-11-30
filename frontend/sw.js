// Invisible Impact Predictor — service worker.
// App files: network first, so updates show straight away; the cached copy is used offline.
// Map tiles and the map library: cached as you browse, so saved trips still show a map offline.
// Live data (/api) is never cached: stale health data would be misleading (saved trips are kept
// by the page itself and are clearly labelled as not live).
const CACHE = "iip-v11", TILES = "iip-tiles-v1", MAX_TILES = 1500;
const SHELL = ["/", "/static/css/app.css", "/static/css/theme.css", "/static/js/core.js", "/static/js/dashboard.js", "/static/js/map.js",
  "/static/js/features.js", "/static/js/profile.js", "/static/js/chat.js", "/static/js/extras.js", "/static/js/travel.js", "/static/js/hazards.js", "/manifest.webmanifest",
  "/static/icons/icon.svg", "/static/icons/icon-192.png"];
const TILE_HOSTS = ["server.arcgisonline.com", "tile.openstreetmap.org"];
const LIB_HOSTS = ["unpkg.com"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE && k !== TILES).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
async function trimTiles() {
  const c = await caches.open(TILES), keys = await c.keys();
  for (let i = 0; i < keys.length - MAX_TILES; i++) await c.delete(keys[i]);
}
const keep = res => res && (res.ok || res.type === "opaque");
self.addEventListener("fetch", e => {
  if (e.request.method !== "GET") return;
  const url = new URL(e.request.url);
  if (TILE_HOSTS.some(h => url.hostname.endsWith(h))) {          // tiles: cache first
    e.respondWith(caches.open(TILES).then(c => c.match(e.request).then(hit => hit || fetch(e.request).then(res => {
      if (keep(res)) { c.put(e.request, res.clone()); if (Math.random() < 0.02) trimTiles(); }
      return res;
    }))));
    return;
  }
  const lib = LIB_HOSTS.includes(url.hostname);
  if (!lib && (url.origin !== location.origin || url.pathname.startsWith("/api/"))) return;
  e.respondWith(
    fetch(e.request).then(res => {
      if (keep(res)) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(e.request, copy)); }
      return res;
    }).catch(() => caches.match(e.request).then(r => r || (lib ? Response.error() : caches.match("/"))))
  );
});
