"use strict";

/* Service Worker minimal du Trône de la Forge.
 * Aucun cache de /api, /actions ou /fragments.
 * Affiche uniquement la page de secours lorsque le serveur local est arrêté.
 */

const PAGE_ARRETE = `<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Trône arrêté — Trône de la Forge</title>
  <style>
    body {
      margin: 0;
      min-height: 100vh;
      display: grid;
      place-items: center;
      background: #f6f5f2;
      color: #1e1d1a;
      font: 15px/1.5 -apple-system, "SF Pro Text", system-ui, sans-serif;
    }
    main {
      max-width: 460px;
      background: #ffffff;
      border: 1px solid #e3e1db;
      border-radius: 8px;
      padding: 24px 28px;
    }
    h1 { font-size: 18px; margin: 0 0 8px; color: #2c5a85; }
    p { margin: 0 0 14px; color: #5f5c55; }
    code {
      font-family: ui-monospace, "SFMono-Regular", Menlo, monospace;
      background: #e8eef4;
      color: #1e1d1a;
      padding: 2px 6px;
      border-radius: 4px;
    }
    a {
      display: inline-block;
      padding: 7px 14px;
      background: #2c5a85;
      color: #ffffff;
      text-decoration: none;
      border-radius: 4px;
      font-size: 13px;
    }
  </style>
</head>
<body>
  <main>
    <h1>Trône arrêté</h1>
    <p>Trône arrêté — lancez <code>trone start</code> dans le terminal.</p>
    <a href="/">Réessayer</a>
  </main>
</body>
</html>`;

self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  const url = new URL(req.url);

  // Ne jamais intercepter ni mettre en cache /api, /actions, /fragments ou les mutations
  if (
    req.method !== "GET" ||
    url.pathname.startsWith("/api") ||
    url.pathname.startsWith("/actions") ||
    url.pathname.startsWith("/fragments")
  ) {
    return;
  }

  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req).catch(
        () =>
          new Response(PAGE_ARRETE, {
            status: 503,
            headers: {
              "Content-Type": "text/html; charset=utf-8",
              "Cache-Control": "no-store",
            },
          })
      )
    );
  }
});
