/* quiz-hotdeal 웹버전 service worker.
   설치형 앱(PWA) 조건을 채우기 위한 최소 SW 이고, 오프라인에서도 마지막으로 본 화면을 연다.
   - 같은 출처(quiz-hotdeal Pages)만 다룬다. raw.githubusercontent.com·Render API 는 브라우저가
     직접 부르게 두어 늘 최신 데이터를 받는다.
   - 네트워크 우선, 실패하면 캐시. 캐시는 페이지·매니페스트·아이콘만 담는다(데이터 JSON 제외).
   - 캐시 이름을 올릴 때는 index.html 의 manifest 링크 쿼리(?v=YYYYMMDDx)도 같이 올린다.
     설치된 PWA 가 옛 매니페스트(옛 앱 이름)를 계속 보여주지 않게 하는 짝이다. */
const CACHE_NAME = "quiz-hotdeal-web-v3";
const PRECACHE = [
  "./",
  "./index.html",
  "./manifest.webmanifest?v=20261212b",
  "./web/web.css",
  "./web/web.js",
  "./icons/icon-192.png",
  "./icons/icon-512.png",
  "./icons/apple-touch-icon.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(PRECACHE))
      .catch(() => undefined)
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") { return; }
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) { return; }
  if (url.pathname.endsWith(".json") || url.pathname.endsWith(".webmanifest")) { return; }
  event.respondWith(
    fetch(request, { cache: "no-cache" })
      .then((response) => {
        if (response && response.ok) {
          const copy = response.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(request, copy)).catch(() => undefined);
        }
        return response;
      })
      .catch(() => caches.match(request).then((cached) => cached || caches.match("./index.html")))
  );
});
