"use strict";

/* Service Worker minimal du Trône de la Forge.
 * Aucun cache de /api/, /actions ou /fragments (zéro Cache API).
 * Affiche uniquement la page de secours lorsque le serveur local est arrêté.
 */

const SW_VERSION = "trone-v0.5.1-assistant";

const PAGE_ARRETE = `<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Trône arrêté — Trône de la Forge</title>
</head>
<body>
  <main>
    <h1>Trône arrêté</h1>
    <p>Trône arrêté — lancez <code>trone start</code> dans le terminal.</p>
    <p><a href="/">Réessayer</a></p>
  </main>
</body>
</html>`;

const EN_TETES_HORS_LIGNE = {
  "Content-Type": "text/html; charset=utf-8",
  "Cache-Control": "no-store",
  "Content-Security-Policy":
    "default-src 'self'; script-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
};

self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  const url = new URL(req.url);

  // Ne jamais intercepter ni mettre en cache /api/, /actions, /fragments ou les mutations
  if (
    req.method !== "GET" ||
    url.pathname === "/api" ||
    url.pathname.startsWith("/api/") ||
    url.pathname === "/actions" ||
    url.pathname.startsWith("/actions/") ||
    url.pathname === "/fragments" ||
    url.pathname.startsWith("/fragments/")
  ) {
    return;
  }

  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req).catch(
        () =>
          new Response(PAGE_ARRETE, {
            status: 503,
            headers: EN_TETES_HORS_LIGNE,
          })
      )
    );
  }
});
