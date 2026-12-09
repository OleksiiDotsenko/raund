// Оболонка сторінки учня зберігається на пристрої після першого відкриття (ТЗ, частина 2, 3.3).
// Спершу мережа, щоб нова версія приходила одразу; копія — коли мережі немає, вона мовчить чи сервер перезапускається.
// Відповіді /api/ і сторінка вчителя сюди не потрапляють.
const CACHE = "raund-shell-v2";
const PAGE = "/u/";
const SHELL = [PAGE, "/static/common/base.css", "/static/common/strings.js", "/static/common/sha256.js",
  "/static/student/student.css", "/static/student/student.js", "/static/student/code.js"];
const WAIT_MS = 6000;

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k.startsWith("raund-") && k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

async function networkFirst(request, key) {
  const cache = await caches.open(CACHE);
  const net = fetch(request).then(r => {
    if (r.ok) cache.put(key, r.clone());      // помилку проксі (502) за сторінку не зберігаємо
    return r;
  });
  const late = new Promise(res => setTimeout(res, WAIT_MS, null));
  try {
    const r = await Promise.race([net, late]);
    if (r && r.status < 500) return r;
  } catch { /* немає мережі */ }
  return (await cache.match(key)) || net;
}

self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (url.origin !== location.origin || e.request.method !== "GET") return;
  if (e.request.mode === "navigate") {
    if (url.pathname.startsWith("/u/") && url.pathname !== "/u/sw.js") e.respondWith(networkFirst(e.request, PAGE));
    return;
  }
  if (SHELL.includes(url.pathname)) e.respondWith(networkFirst(e.request, url.pathname));
});
