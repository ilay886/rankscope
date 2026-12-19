// RankScope app shell: lets phones and computers install RankScope as an app.
// Data always comes live from the server; only the static files are cached for a faster start.
const CACHE = "rankscope-v3";  // bump on big releases: old cached files are dropped on activate
self.addEventListener("install", (e) => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(
  caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim())));

// Save a good answer, and drop older versions of the same file (same path, different ?v=)
async function save(req, resp) {
  const c = await caches.open(CACHE);
  await c.put(req, resp);
  const u = new URL(req.url);
  if (!u.search) return;
  const old = await c.keys(u.origin + u.pathname, { ignoreSearch: true });
  await Promise.all(old.filter((k) => k.url !== req.url).map((k) => c.delete(k)));
}
const fromNetwork = (req) => fetch(req).then((r) => {
  if (r.ok) save(req, r.clone()).catch(() => {});
  return r;
});

self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin || !u.pathname.startsWith("/static/")) return;
  if (u.searchParams.has("v")) {
    // A file with a version in its address never changes (the server gives a changed file a new version),
    // so the saved copy is used right away without asking the server.
    e.respondWith(caches.match(e.request).then((hit) => hit || fromNetwork(e.request)));
    return;
  }
  // No version: network first so updates show up right away; fall back to the saved copy when offline
  e.respondWith(fromNetwork(e.request).catch(() => caches.match(e.request)));
});
