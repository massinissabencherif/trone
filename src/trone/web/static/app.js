"use strict";

/* Script client du Trône de la Forge (aucun script en ligne dans le HTML). */
(function () {
  // Configuration sécurisée htmx (section 7)
  if (window.htmx && window.htmx.config) {
    window.htmx.config.allowEval = false;
    window.htmx.config.selfRequestsOnly = true;
    window.htmx.config.includeIndicatorStyles = false;
  }

  // Enregistrement du service worker (mode hors ligne si le serveur est arrêté)
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {
        // Ignoré silencieusement si le navigateur refuse le SW
      });
    });
  }

  // Marquage de la dernière visite par POST protégé (GET / reste strictement pur)
  const metaCsrf = document.querySelector('meta[name="trone-csrf"]');
  if (metaCsrf && metaCsrf.content) {
    fetch("/api/visite", {
      method: "POST",
      headers: { "X-Trone-CSRF": metaCsrf.content },
      credentials: "same-origin",
    }).catch(() => {
      // Ignoré silencieusement si la page se ferme ou si le serveur s'arrête
    });
  }

  // ── Bandeau d'attente Touch ID (jusqu'à 60 s) ───────────────────────────────
  const bandeauTouchId = document.getElementById("bandeau-touch-id");

  function definirAttenteTouchId(actif, element) {
    if (bandeauTouchId) {
      bandeauTouchId.hidden = !actif;
    }
    if (element) {
      const form = element.closest ? element.closest("form") : null;
      if (form) {
        form.querySelectorAll("button[type='submit']").forEach((btn) => {
          btn.disabled = actif;
        });
      }
    }
  }

  function estActionTouchId(elt) {
    if (!elt || !elt.closest) return false;
    return Boolean(elt.closest("[data-touch-id='true']"));
  }

  document.body.addEventListener("htmx:beforeRequest", (evt) => {
    if (estActionTouchId(evt.detail && evt.detail.elt)) {
      definirAttenteTouchId(true, evt.detail.elt);
    }
  });

  for (const nomEvt of ["htmx:afterRequest", "htmx:responseError", "htmx:sendError"]) {
    document.body.addEventListener(nomEvt, (evt) => {
      if (estActionTouchId(evt.detail && evt.detail.elt)) {
        definirAttenteTouchId(false, evt.detail.elt);
      }
    });
  }

  // ── Confirmation explicite des ordres ───────────────────────────────────────
  document.body.addEventListener("htmx:confirm", (evt) => {
    const elt = evt.detail && evt.detail.elt;
    if (!elt) return;
    const msg = elt.getAttribute("data-confirm-message");
    if (!msg) return;
    evt.preventDefault();
    if (window.confirm(msg)) {
      evt.detail.issueRequest(true);
    }
  });

  // ── Réinitialisation du champ idée après envoi ──────────────────────────────
  document.body.addEventListener("htmx:afterRequest", (evt) => {
    const elt = evt.detail && evt.detail.elt;
    if (elt && elt.id === "form-idee" && evt.detail.successful) {
      const champ = document.getElementById("champ-idee");
      if (champ) {
        champ.value = "";
      }
    }
  });

  // ── Synchronisation cartouche -> champion actuel & passages (ordre Banc) ───
  function synchroniserCartoucheBanc() {
    const select = document.getElementById("ordre-banc-cartouche");
    const champChampion = document.getElementById("ordre-banc-champion");
    const champPassages = document.getElementById("ordre-banc-passages");
    if (!select) return;
    const opt = select.options[select.selectedIndex];
    if (!opt) return;
    if (champChampion) {
      champChampion.value = opt.getAttribute("data-champion") || "";
    }
    if (champPassages) {
      const pMin = opt.getAttribute("data-passages-min") || "1";
      const pDef = opt.getAttribute("data-passages-defaut") || pMin;
      champPassages.min = pMin;
      champPassages.value = pDef;
    }
  }

  const selectCartouche = document.getElementById("ordre-banc-cartouche");
  if (selectCartouche) {
    selectCartouche.addEventListener("change", synchroniserCartoucheBanc);
  }

  // Bouton « Relancer contre le champion actuel » sur une carte obsolète
  document.body.addEventListener("click", (evt) => {
    const btn = evt.target && evt.target.closest ? evt.target.closest("[data-relancer-cartouche]") : null;
    if (!btn) return;
    const cartouche = btn.getAttribute("data-relancer-cartouche") || "";
    const champion = btn.getAttribute("data-relancer-champion") || "";
    const select = document.getElementById("ordre-banc-cartouche");
    const champChampion = document.getElementById("ordre-banc-champion");
    const zoneOrdres = document.getElementById("zone-ordres");
    if (select && cartouche) {
      select.value = cartouche;
      synchroniserCartoucheBanc();
    }
    if (champChampion && champion) {
      champChampion.value = champion;
    }
    if (zoneOrdres && zoneOrdres.scrollIntoView) {
      zoneOrdres.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  });

  // ── Notifications pour toute NOUVELLE carte d'approbation depuis l'ouverture
  const cartesConnues = new Set();

  function lireIdsCartes() {
    const zone = document.getElementById("approbations-contenu");
    if (!zone) return [];
    const brut = zone.getAttribute("data-carte-ids") || "";
    return brut
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
  }

  // Initialise avec les cartes déjà présentes à l'ouverture (jamais de notification au chargement)
  for (const id of lireIdsCartes()) {
    cartesConnues.add(id);
  }

  const btnNotif = document.getElementById("btn-notifications");

  function majBoutonNotifications() {
    if (!btnNotif) return;
    if (!("Notification" in window)) {
      btnNotif.textContent = "Notifications indisponibles";
      btnNotif.disabled = true;
      return;
    }
    if (Notification.permission === "granted") {
      btnNotif.textContent = "Notifications activées";
      btnNotif.disabled = true;
    } else if (Notification.permission === "denied") {
      btnNotif.textContent = "Notifications bloquées";
      btnNotif.disabled = true;
    } else {
      btnNotif.textContent = "Activer les notifications";
      btnNotif.disabled = false;
    }
  }

  if (btnNotif) {
    majBoutonNotifications();
    btnNotif.addEventListener("click", () => {
      if (!("Notification" in window)) return;
      Notification.requestPermission().then(() => {
        majBoutonNotifications();
      });
    });
  }

  document.body.addEventListener("htmx:afterSwap", (evt) => {
    const cible = evt.detail && evt.detail.target;
    if (!cible || (cible.id !== "approbations-contenu" && !cible.querySelector("#approbations-contenu"))) {
      return;
    }
    const nouveaux = [];
    for (const id of lireIdsCartes()) {
      if (!cartesConnues.has(id)) {
        cartesConnues.add(id);
        nouveaux.push(id);
      }
    }
    if (nouveaux.length > 0 && "Notification" in window && Notification.permission === "granted") {
      const titre =
        nouveaux.length === 1
          ? "Trône de la Forge — nouvelle approbation"
          : `Trône de la Forge — ${nouveaux.length} nouvelles approbations`;
      const corps =
        nouveaux.length === 1
          ? `Carte en attente : ${nouveaux[0]}`
          : `Nouvelles cartes : ${nouveaux.join(", ")}`;
      try {
        new Notification(titre, { body: corps, icon: "/static/icon-192.png" });
      } catch (_err) {
        // Ignoré si le navigateur bloque la notification
      }
    }
  });
})();
