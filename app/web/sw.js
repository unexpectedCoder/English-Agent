"use strict";

// Bump the version suffix whenever the app shell changes so clients pick up
// the new assets and the old cache is deleted on activate.
const CACHE = "english-agent-shell-v14";

// The offline shell. The report and items pages are included so their layout
// still loads without a connection (their data still needs the API).
const PRECACHE = [
  "/app",
  "/app/report",
  "/app/items",
  "/app/static/app.css",
  "/app/static/app.js",
  "/app/static/report.js",
  "/app/static/items.js",
  "/app/manifest.webmanifest",
  "/app/static/icons/icon-192.png",
  "/app/static/icons/icon-512.png",
];

// Read endpoints that should fail with a clear English message when offline.
const API_PREFIXES = ["/today", "/drills", "/reports", "/items", "/health"];

const OFFLINE_DETAIL = "You appear to be offline. Reconnect and try again.";

function isApi(pathname) {
  return API_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  );
}

function offlineResponse() {
  return new Response(JSON.stringify({ detail: OFFLINE_DETAIL }), {
    status: 503,
    headers: { "Content-Type": "application/json" },
  });
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(CACHE);
      // Add entries individually so one failed asset cannot abort the whole
      // install, and log any that fail to make offline issues visible.
      await Promise.all(
        PRECACHE.map(async (url) => {
          try {
            await cache.add(url);
          } catch (error) {
            console.warn("Precache failed for", url, error);
          }
        }),
      );
      await self.skipWaiting();
    })(),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys.filter((key) => key !== CACHE).map((key) => caches.delete(key)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

async function networkFirst(request) {
  try {
    return await fetch(request);
  } catch (_error) {
    return offlineResponse();
  }
}

async function navigationFallback(request) {
  const url = new URL(request.url);
  let target = "/app";
  if (url.pathname.startsWith("/app/report")) {
    target = "/app/report";
  } else if (url.pathname.startsWith("/app/items")) {
    target = "/app/items";
  }

  try {
    return await fetch(request);
  } catch (_error) {
    const cache = await caches.open(CACHE);
    const cached = await cache.match(target);
    return cached || offlineResponse();
  }
}

async function cacheFirst(request) {
  const cache = await caches.open(CACHE);
  const cached = await cache.match(request, { ignoreSearch: true });
  if (cached) {
    return cached;
  }

  try {
    const response = await fetch(request);
    if (response && response.ok) {
      cache.put(request, response.clone());
    }
    return response;
  } catch (_error) {
    return offlineResponse();
  }
}

self.addEventListener("fetch", (event) => {
  const { request } = event;

  // Never cache or intercept non-GET requests; let them reach the network.
  if (request.method !== "GET") {
    return;
  }

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) {
    return;
  }

  // Offline app shell for page navigations.
  if (request.mode === "navigate") {
    if (url.pathname === "/app" || url.pathname.startsWith("/app/")) {
      event.respondWith(navigationFallback(request));
    }
    return;
  }

  // Static shell assets are served cache-first.
  if (url.pathname.startsWith("/app/")) {
    event.respondWith(cacheFirst(request));
    return;
  }

  // API reads are network-first with a clear offline error.
  if (isApi(url.pathname)) {
    event.respondWith(networkFirst(request));
  }
});
