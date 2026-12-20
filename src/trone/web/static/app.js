"use strict";

/* Trône de la Forge v0.2 — phrase-instrument, anneau, lentilles, rail, palette ⌘K.
 * Aucun HTML brut injecté (DOM construit exclusivement via textContent / createElement).
 * Aucun style en ligne (placement par CSSStyleSheet / adoptedStyleSheets et attributs SVG).
 */
(function () {
  // Configuration sécurisée htmx (section 7)
  if (window.htmx && window.htmx.config) {
    window.htmx.config.allowEval = false;
    window.htmx.config.selfRequestsOnly = true;
    window.htmx.config.includeIndicatorStyles = false;
  }

  // Enregistrement du service worker (mode hors ligne serveur arrêté)
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
    });
  }

  const metaCsrf = document.querySelector('meta[name="trone-csrf"]');
  const CSRF = metaCsrf ? metaCsrf.content : "";

  const $ = (sel) => document.querySelector(sel);
  const SVG_NS = "http://www.w3.org/2000/svg";
  const RE_STATION_ID = /^[a-z0-9-]+$/;
  const RE_URL_SORTIE_VEILLE = /^\/sortie\/veille\/[0-9a-f]{16}$/;
  const MOUVEMENT_REDUIT = () =>
    Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  const LIBELLE_ETAT = {
    pret: "prête",
    travaille: "au travail",
    attend: "attend ta décision",
    erreur: "en erreur",
    "a-venir": "à venir",
  };

  function h(tag, attrs = {}, ...enfants) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k.toLowerCase() === "style") continue;
      if (k === "class") el.className = v;
      else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
      else if (v !== null && v !== undefined && v !== false) el.setAttribute(k, v === true ? "" : String(v));
    }
    for (const c of enfants.flat()) {
      if (c !== null && c !== undefined && c !== false) {
        el.append(c.nodeType ? c : String(c));
      }
    }
    return el;
  }

  function svgEl(tag, attrs = {}) {
    const el = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k.toLowerCase() === "style") continue;
      el.setAttribute(k, String(v));
    }
    return el;
  }

  function trouverParDataset(conteneur, selecteur, prop, valeur) {
    if (!conteneur || valeur === null || valeur === undefined || valeur === "") return null;
    const liste = conteneur.querySelectorAll(selecteur);
    for (const el of liste) {
      if (el.dataset && el.dataset[prop] === valeur) return el;
    }
    return null;
  }

  function cleSegment(seg) {
    if (!seg) return "";
    if (typeof seg.cle === "string" && seg.cle) return seg.cle;
    return `${seg.station || ""}:${seg.type || "information"}`;
  }

  function cleRail(ev) {
    if (!ev) return "";
    if (typeof ev.cle === "string" && ev.cle) return ev.cle;
    if (ev.classe === "maintenant") return "rail:maintenant";
    return `rail:${ev.classe || ""}:${ev.station || ""}:${ev.ts || ev.quoi || ""}`;
  }

  function cleItem(item) {
    if (!item) return "item";
    if (item.id) return `id:${item.id}`;
    const t = (item.meta && item.meta.type) || "";
    return `txt:${t}:${item.quoi || ""}`;
  }

  function cleGeste(geste, prefixe) {
    return `${prefixe}:${geste.action || ""}:${geste.url || ""}:${geste.libelle || ""}`;
  }

  function glyphe(etat) {
    const g = svgEl("svg", { class: "glyphe", viewBox: "0 0 14 14", "aria-hidden": "true" });
    if (etat === "pret") {
      g.append(svgEl("circle", { cx: 7, cy: 7, r: 5, fill: "var(--pret)" }));
    } else if (etat === "travaille") {
      g.append(svgEl("circle", { cx: 7, cy: 7, r: 5.25, fill: "none", stroke: "var(--accent)", "stroke-width": 1.5 }));
      g.append(svgEl("circle", { cx: 7, cy: 7, r: 2.2, fill: "var(--accent)" }));
    } else if (etat === "attend") {
      g.append(svgEl("circle", { cx: 7, cy: 7, r: 5.25, fill: "none", stroke: "var(--accent)", "stroke-width": 2 }));
    } else if (etat === "erreur") {
      g.append(svgEl("path", { d: "M7 1.5 L12.8 12 H1.2 Z", fill: "none", stroke: "var(--alerte)", "stroke-width": 1.6 }));
    } else {
      g.append(svgEl("circle", { cx: 7, cy: 7, r: 5, fill: "none", stroke: "var(--faible)", "stroke-width": 1, "stroke-dasharray": "2 2" }));
    }
    return g;
  }

  // ── Feuille CSS construite (compatible CSP sans aucun style en ligne) ────────
  let feuillePlacement = null;
  let reglesStationsCss = "";
  let regleLentilleCss = "";

  function majFeuillePlacement() {
    if (typeof CSSStyleSheet !== "function" || !("adoptedStyleSheets" in document)) {
      return;
    }
    if (!feuillePlacement) {
      feuillePlacement = new CSSStyleSheet();
      document.adoptedStyleSheets = [...document.adoptedStyleSheets, feuillePlacement];
    }
    feuillePlacement.replaceSync(`${reglesStationsCss}\n${regleLentilleCss}`);
  }

  // ── État client centralisé ───────────────────────────────────────────────────
  let vueCourante = null;
  let ouverte = null; // Clé métier station (ex. "banc")
  let porteOuverte = null; // Clé métier segment (ex. "banc:decision")
  let declencheur = null;
  let declencheurStationId = null;
  let positions = {};
  let requetesTouchIdEnCours = 0;
  const TOUCH_ID_MSG_DEFAUT = "Pose ton doigt sur Touch ID… (délai jusqu'à 60 s)";
  const TOUCH_ID_MSG_ATELIER = "Pose ton doigt sur Touch ID (forge-atelier)… (délai jusqu'à 75 s)";
  let messageTouchIdCourant = TOUCH_ID_MSG_DEFAUT;
  let minuteurAvis = null;
  let cartesInitialisees = false;
  const cartesConnues = new Set();

  // État unique centralisé pour les gestes forts (maintien 350 ms)
  let gesteFortActif = null;
  let compteurGesteFort = 0;

  // Verrou et génération pour les rafraîchissements /api/vue (un seul en vol)
  let controleurRafraichissement = null;
  let generationRafraichissement = 0;
  let generationAppliquee = 0;

  function estGesteFortEnCours() {
    return gesteFortActif !== null;
  }

  function annulerGesteFort() {
    if (!gesteFortActif) return;
    const actif = gesteFortActif;
    gesteFortActif = null;
    clearTimeout(actif.timer);
    if (actif.bouton) {
      actif.bouton.classList.remove("tient");
    }
  }

  function annulerRafraichissementEnCours() {
    generationRafraichissement += 1;
    if (controleurRafraichissement !== null) {
      const ancien = controleurRafraichissement;
      controleurRafraichissement = null;
      ancien.abort();
    }
  }

  // Annulation défensive de tout geste fort en cas de perte de focus/visibilité/pointeur
  window.addEventListener("blur", annulerGesteFort);
  window.addEventListener("pagehide", annulerGesteFort);
  window.addEventListener("pointercancel", annulerGesteFort);
  window.addEventListener("pointerup", (e) => {
    if (
      gesteFortActif &&
      gesteFortActif.source === "pointer" &&
      (gesteFortActif.pointerId === null || e.pointerId === gesteFortActif.pointerId)
    ) {
      annulerGesteFort();
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) annulerGesteFort();
  });

  // ── API JSON protégée (X-Trone-CSRF + same-origin) ───────────────────────────
  async function apiRequete(
    url,
    { method = "GET", body = null, touchId = false, touchIdMessage = TOUCH_ID_MSG_DEFAUT, signal = undefined } = {}
  ) {
    const headers = {};
    if (CSRF) headers["X-Trone-CSRF"] = CSRF;
    if (body !== null) headers["Content-Type"] = "application/json";

    if (touchId) {
      annulerRafraichissementEnCours();
      requetesTouchIdEnCours += 1;
      messageTouchIdCourant = touchIdMessage || TOUCH_ID_MSG_DEFAUT;
      majBandeauTouchId();
    }
    try {
      const resp = await fetch(url, {
        method,
        headers,
        body: body !== null ? JSON.stringify(body) : undefined,
        credentials: "same-origin",
        signal,
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        const msg = data.message || `Erreur HTTP ${resp.status}`;
        const code = data.code ? `[${data.code}] ` : "";
        throw new Error(code + msg);
      }
      return data;
    } finally {
      if (touchId) {
        requetesTouchIdEnCours = Math.max(0, requetesTouchIdEnCours - 1);
        if (requetesTouchIdEnCours === 0) messageTouchIdCourant = TOUCH_ID_MSG_DEFAUT;
        majBandeauTouchId();
      }
    }
  }

  function majBandeauTouchId() {
    const bandeau = $("#bandeau-touch-id");
    if (!bandeau) return;
    const texteEl = bandeau.querySelector("span");
    if (texteEl) texteEl.textContent = messageTouchIdCourant;
    bandeau.hidden = requetesTouchIdEnCours === 0;
  }

  function avis(texte) {
    const el = $("#avis");
    if (!el) return;
    el.textContent = texte;
    el.classList.add("vu");
    clearTimeout(minuteurAvis);
    minuteurAvis = setTimeout(() => el.classList.remove("vu"), 3200);
  }

  // Marquage de la dernière visite (GET / reste strictement pur)
  if (CSRF) {
    fetch("/api/visite", {
      method: "POST",
      headers: { "X-Trone-CSRF": CSRF },
      credentials: "same-origin",
    }).catch(() => {});
  }

  // ── Notifications navigateur (nouvelle carte d'approbation uniquement) ───────
  const btnNotif = $("#btn-notifications");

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
      Notification.requestPermission().then(majBoutonNotifications);
    });
  }

  function verifierNouvellesApprobations(ids) {
    const liste = Array.isArray(ids) ? ids : [];
    if (!cartesInitialisees) {
      liste.forEach((id) => cartesConnues.add(id));
      cartesInitialisees = true;
      return;
    }
    const nouveaux = [];
    for (const id of liste) {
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
        nouveaux.length === 1 ? `Carte en attente : ${nouveaux[0]}` : `Nouvelles cartes : ${nouveaux.join(", ")}`;
      try {
        new Notification(titre, { body: corps, icon: "/static/icon-192.png" });
      } catch (_err) {
        // Ignoré si bloqué
      }
    }
  }

  function formaterSpecCommande(cmd) {
    if (!cmd || typeof cmd !== "object") return "(spécification indisponible)";
    const entete = [
      `Commande : ${cmd.titre || cmd.id || ""}`,
      `Dépôt : ${cmd.depot || "—"} · Voie : ${cmd.voie || "normale"} · État : ${cmd.etat || "—"}`,
    ];
    if (cmd.spec) {
      return `${entete.join("\n")}\n\n${cmd.spec}`;
    }
    if (cmd.demande) {
      return `${entete.join("\n")}\n\nSpécification non encore rédigée.\n\nDemande :\n${cmd.demande}`;
    }
    return `${entete.join("\n")}\n\n(aucune spécification disponible pour l'instant)`;
  }

  function formaterLivraisonCommande(cmd) {
    if (!cmd || typeof cmd !== "object") return "(livraison indisponible)";
    const lignes = [
      `Commande : ${cmd.titre || cmd.id || ""}`,
      `Dépôt : ${cmd.depot || "—"} · Voie : ${cmd.voie || "normale"} · État : ${cmd.etat || "—"}`,
    ];
    if (cmd.branche) {
      const sha = cmd.head_sha ? ` (${String(cmd.head_sha).slice(0, 12)})` : "";
      lignes.push(`Branche : ${cmd.branche}${sha}`);
    }
    if (cmd.merge_sha) lignes.push(`Fusion : ${cmd.merge_sha}`);
    if (cmd.motif_echec) lignes.push(`Motif d'échec : ${cmd.motif_echec}`);
    if (cmd.motif_attente) lignes.push(`Motif d'attente : ${cmd.motif_attente}`);
    if (cmd.etape_interrompue) lignes.push(`Étape interrompue : ${cmd.etape_interrompue}`);

    const passes = Array.isArray(cmd.passes) ? cmd.passes : [];
    let livraisonMd = null;
    for (let i = passes.length - 1; i >= 0; i -= 1) {
      if (passes[i] && typeof passes[i].livraison_markdown === "string" && passes[i].livraison_markdown.trim()) {
        livraisonMd = passes[i].livraison_markdown;
        break;
      }
    }
    if (livraisonMd) {
      return `${lignes.join("\n")}\n\n${livraisonMd}`;
    }
    if (cmd.livraison && typeof cmd.livraison === "object") {
      return `${lignes.join("\n")}\n\n${JSON.stringify(cmd.livraison, null, 2)}`;
    }
    if (cmd.spec) {
      return `${lignes.join("\n")}\n\nSpécification :\n${cmd.spec}`;
    }
    if (cmd.demande) {
      return `${lignes.join("\n")}\n\nDemande :\n${cmd.demande}`;
    }
    return `${lignes.join("\n")}\n\n(aucune livraison disponible pour l'instant)`;
  }

  // ── Exécution des vrais gestes ───────────────────────────────────────────────
  async function executerGeste(geste, bouton) {
    if (!geste) return;
    if (geste.action === "rapport") {
      try {
        const res = await apiRequete(geste.url);
        ouvrirPanneauTexte(`Rapport · ${res.id || ""}`, res.rapport || "(rapport vide)");
      } catch (err) {
        avis(err.message);
      }
      return;
    }
    if (geste.action === "sortie") {
      try {
        const res = await apiRequete(geste.url);
        ouvrirPanneauTexte(`Sortie · ${res.id || ""}`, res.texte || "(aucune sortie pour l'instant)");
      } catch (err) {
        avis(err.message);
      }
      return;
    }
    if (geste.action === "voir_spec" || geste.action === "voir_livraison") {
      try {
        const res = await apiRequete(geste.url);
        const cmd = res.commande || {};
        const prefixe = geste.action === "voir_spec" ? "Spec" : "Livraison";
        const titreCmd = cmd.titre || geste.titre_commande || cmd.id || "";
        const contenu =
          geste.action === "voir_spec" ? formaterSpecCommande(cmd) : formaterLivraisonCommande(cmd);
        ouvrirPanneauTexte(`${prefixe} · ${titreCmd}`, contenu);
      } catch (err) {
        avis(err.message);
      }
      return;
    }
    if (geste.action === "transformer_idee") {
      const texteInitial = (geste.payload && geste.payload.texte) || "";
      ouvrirPanneauPalette(
        "Passer une commande",
        construireFormulaireCommande({ texteInitial, onSucces: fermerPalette })
      );
      return;
    }
    if (geste.action === "corriger_spec" || geste.action === "renvoyer") {
      const titrePanneau =
        geste.action === "corriger_spec"
          ? `Corriger la spec · ${geste.titre_commande || ""}`
          : `Renvoyer · ${geste.titre_commande || ""}`;
      ouvrirPanneauPalette(
        titrePanneau,
        construireFormulaireRemarque(geste, { onSucces: fermerPalette })
      );
      return;
    }
    if (geste.confirmer && !window.confirm(geste.confirmer)) {
      return;
    }
    if (bouton) bouton.disabled = true;
    try {
      if (geste.action === "promouvoir") {
        const res = await apiRequete(geste.url, { method: "POST", body: geste.payload || {}, touchId: true });
        avis(`Promotion enregistrée (${res.cartouche || "Banc"}).`);
      } else if (geste.action === "enregistrer") {
        const res = await apiRequete(geste.url, { method: "POST", body: {}, touchId: true });
        avis(res.message || "Enregistré et envoyé.");
      } else if (geste.action === "envoyer") {
        const res = await apiRequete(geste.url, { method: "POST", body: {} });
        avis(res.message || "Envoi réussi.");
      } else if (geste.action === "refuser") {
        await apiRequete(geste.url, { method: "POST", body: geste.payload || {} });
        avis("Carte classée au registre.");
      } else if (geste.action === "classer_deja_champions") {
        const res = await apiRequete(geste.url, { method: "POST", body: {} });
        avis(`${res.classees || 0} carte(s) déjà champion classée(s).`);
      } else if (geste.action === "changer_idee") {
        await apiRequete(geste.url, { method: "PATCH", body: geste.payload || {} });
        avis("Idée mise à jour.");
      } else if (geste.action === "valider_spec") {
        const res = await apiRequete(geste.url, { method: "POST", body: geste.payload || {} });
        const errLanc = res && res.commande && res.commande.erreur_lancement;
        if (errLanc && errLanc.message) {
          avis(`Spec validée, fabrication en attente : ${errLanc.message}`);
        } else {
          avis("Spec validée, fabrication lancée.");
        }
      } else if (geste.action === "lancer_fabrication") {
        await apiRequete(geste.url, { method: "POST", body: geste.payload || {} });
        avis("Fabrication lancée.");
      } else if (geste.action === "accepter") {
        await apiRequete(geste.url, {
          method: "POST",
          body: geste.payload || {},
          touchId: true,
          touchIdMessage: TOUCH_ID_MSG_ATELIER,
        });
        avis("Commande acceptée.");
      } else if (geste.action === "abandonner") {
        await apiRequete(geste.url, { method: "POST", body: geste.payload || {} });
        avis("Commande abandonnée.");
      } else if (geste.action === "reessayer") {
        await apiRequete(geste.url, { method: "POST", body: geste.payload || {} });
        avis("Nouvel essai lancé.");
      } else if (geste.action === "reprendre") {
        await apiRequete(geste.url, { method: "POST", body: geste.payload || {} });
        avis("Reprise de la commande lancée.");
      }
      await rafraichirVue({ forcer: true });
    } catch (err) {
      avis(err.message);
      await rafraichirVue({ forcer: true });
    } finally {
      if (bouton && document.contains(bouton)) bouton.disabled = false;
    }
  }

  /* Geste fort : maintenir 350 ms sans interruption sur le même bouton connecté (isTrusted exigé) ;
   * geste simple : 1 clic fiable (isTrusted exigé).
   */
  function gesteBouton(geste, focusCle = "") {
    const fort = Boolean(geste.fort);
    const b = h(
      "button",
      {
        type: "button",
        class: "geste" + (fort ? " fort" : ""),
        title: fort ? "Maintenir 350 ms pour confirmer, puis Touch ID" : null,
        "aria-describedby": fort ? "indice-fort" : null,
        "data-focus-cle": focusCle || cleGeste(geste, "geste"),
      },
      h("span", {}, geste.libelle)
    );
    if (!fort) {
      b.addEventListener("click", (e) => {
        if (!e || !e.isTrusted) return;
        if (b.disabled || !b.isConnected || !document.contains(b)) return;
        executerGeste(geste, b);
      });
      return b;
    }

    const debut = (e) => {
      if (!e || !e.isTrusted) return;
      if (b.disabled || !b.isConnected || !document.contains(b)) return;
      if (requetesTouchIdEnCours > 0 || document.hidden) return;
      if (e.type === "pointerdown") {
        if (e.pointerType === "mouse" && e.button !== 0) return;
      } else if (e.type === "keydown") {
        if (e.repeat || (e.key !== "Enter" && e.key !== " ")) return;
        e.preventDefault();
      } else {
        return;
      }

      annulerGesteFort();
      annulerRafraichissementEnCours();

      const jeton = ++compteurGesteFort;
      const pointerId = e.type === "pointerdown" && typeof e.pointerId === "number" ? e.pointerId : null;

      b.classList.add("tient");
      const timer = setTimeout(() => {
        if (!gesteFortActif || gesteFortActif.jeton !== jeton) return;
        if (gesteFortActif.bouton !== b) {
          annulerGesteFort();
          return;
        }
        if (!b.isConnected || !document.contains(b) || b.disabled || document.hidden) {
          annulerGesteFort();
          return;
        }
        const gesteValide = gesteFortActif.geste;
        annulerGesteFort();
        executerGeste(gesteValide, b);
      }, 350);

      gesteFortActif = {
        bouton: b,
        geste,
        timer,
        jeton,
        source: e.type === "pointerdown" ? "pointer" : "keyboard",
        pointerId,
        key: e.type === "keydown" ? e.key : null,
      };
    };

    const fin = (e) => {
      if (!gesteFortActif || gesteFortActif.bouton !== b) return;
      if (
        e &&
        e.type === "keyup" &&
        gesteFortActif.source === "keyboard" &&
        gesteFortActif.key !== null &&
        e.key !== gesteFortActif.key
      ) {
        return;
      }
      if (
        e &&
        e.type === "pointerup" &&
        gesteFortActif.source === "pointer" &&
        gesteFortActif.pointerId !== null &&
        typeof e.pointerId === "number" &&
        e.pointerId !== gesteFortActif.pointerId
      ) {
        return;
      }
      annulerGesteFort();
    };

    b.addEventListener("pointerdown", debut);
    b.addEventListener("keydown", debut);
    b.addEventListener("click", (e) => {
      // Un clic synthétique ou simple ne doit jamais déclencher un geste fort
      e.preventDefault();
    });
    ["pointerup", "pointerleave", "pointercancel", "keyup", "blur"].forEach((ev) =>
      b.addEventListener(ev, fin)
    );
    return b;
  }

  function ligneItem(item, { maxGestes = 4, prefixeFocus = "item" } = {}) {
    const meta = item.meta || {};
    const baseCle = `${prefixeFocus}:${cleItem(item)}`;
    // Aucune URL externe issue de la veille n'est injectée dans href :
    // seul le chemin interne validé `/sortie/veille/<hex16>` est autorisé, avec domaine affiché en texte.
    const quoiEl = h("span", { class: "quoi" }, item.quoi);
    const listeGestes =
      Array.isArray(item.gestes) && item.gestes.length
        ? item.gestes.slice(0, maxGestes)
        : item.geste
          ? [item.geste]
          : [];
    const actionsEnfants = listeGestes.map((g) => gesteBouton(g, cleGeste(g, baseCle)));

    const urlOuverture = typeof meta.url_ouverture === "string" ? meta.url_ouverture : "";
    const domaine = typeof meta.domaine === "string" ? meta.domaine : "";
    if (RE_URL_SORTIE_VEILLE.test(urlOuverture) && domaine) {
      actionsEnfants.push(
        h(
          "a",
          {
            class: "lien-externe",
            href: urlOuverture,
            target: "_blank",
            rel: "noopener",
            "data-focus-cle": `${baseCle}:sortie:${urlOuverture}`,
          },
          domaine
        )
      );
    }

    const actionsEl = actionsEnfants.length ? h("span", { class: "actions-ligne" }, ...actionsEnfants) : null;
    return h(
      "li",
      {},
      h("span", {}, quoiEl, item.detail ? h("span", { class: "detail" }, item.detail) : null),
      actionsEl
    );
  }

  // ── Rendu phrase, anneau, stations, rail ─────────────────────────────────────
  function surligner(seg) {
    const sc = $("#scene");
    if (!sc) return;
    const lies = seg ? seg.lies || [seg.station] : [];
    sc.classList.toggle("sourdine", Boolean(seg));
    document.querySelectorAll(".station").forEach((el) => {
      el.classList.toggle("concernee", lies.includes(el.dataset.id));
    });
  }

  function rendrePhrase(d) {
    const p = $("#phrase");
    if (!p) return;
    const ap = $("#apercu");
    const actif = document.activeElement;
    const cleFocusPorte = actif && actif.classList.contains("porte") ? actif.dataset.segmentCle || null : null;
    const cleFocusApercu = actif && ap && ap.contains(actif) ? actif.dataset.focusCle || null : null;

    annulerGesteFort();
    p.replaceChildren();
    const segs = (d.arbitre && d.arbitre.segments) || [];
    segs.forEach((seg, i) => {
      const cle = cleSegment(seg);
      const estOuverte = porteOuverte !== null && porteOuverte === cle;
      const b = h(
        "button",
        {
          type: "button",
          class: "porte" + (seg.type === "blocage" ? " alerte" : ""),
          "data-segment-cle": cle,
          "data-segment-type": seg.type || "information",
          "data-station": seg.station,
          "aria-expanded": String(estOuverte),
          "aria-controls": "apercu",
          onclick: () => basculerPorte(cle, b),
          onmouseenter: () => surligner(seg),
          onmouseleave: () => {
            if (porteOuverte === null && !ouverte) surligner(null);
          },
          onfocus: () => surligner(seg),
          onblur: () => {
            if (porteOuverte === null && !ouverte) surligner(null);
          },
        },
        seg.texte
      );
      p.append(i ? " " : "", b, seg.suite);
    });
    const ens = $("#ensuite");
    if (ens) ens.textContent = (d.arbitre && d.arbitre.ensuite) || "";

    const avEl = $("#avertissements");
    if (avEl) {
      const avs = Array.isArray(d.avertissements) ? d.avertissements : [];
      avEl.textContent = avs.join(" · ");
      avEl.hidden = avs.length === 0;
    }

    if (porteOuverte !== null) {
      const segOuvert = segs.find((s) => cleSegment(s) === porteOuverte) || null;
      if (segOuvert) {
        remplirApercu(segOuvert);
        surligner(segOuvert);
      } else {
        fermerPorte(false);
      }
    }
    if (cleFocusPorte) {
      const btn = trouverParDataset(p, ".porte", "segmentCle", cleFocusPorte);
      if (btn) btn.focus();
    } else if (cleFocusApercu && ap && !ap.hidden) {
      const cible = trouverParDataset(ap, "[data-focus-cle]", "focusCle", cleFocusApercu);
      if (cible) cible.focus();
    }
  }

  function remplirApercu(seg) {
    const ap = $("#apercu");
    if (!ap || !vueCourante) return;
    const st = vueCourante.stations[seg.station];
    if (!st) return;
    const pref = `apercu:${seg.station}`;
    annulerGesteFort();
    const enfants = (st.items || []).slice(0, 4).map((it) => ligneItem(it, { maxGestes: 3, prefixeFocus: pref }));
    if (st.geste) {
      enfants.push(
        h("li", {}, h("span", { class: "quoi" }, st.nom), gesteBouton(st.geste, cleGeste(st.geste, `${pref}:station`)))
      );
    }
    if (!enfants.length) {
      enfants.push(h("li", {}, h("span", { class: "detail" }, "Rien à afficher ici pour l'instant.")));
    }
    ap.replaceChildren(...enfants);
    ap.hidden = false;
  }

  function basculerPorte(cle, bouton) {
    if (!vueCourante || !cle) return;
    if (porteOuverte === cle) {
      fermerPorte(false);
      return;
    }
    fermerLentille(false);
    fermerPorte(false);
    const segs = (vueCourante.arbitre && vueCourante.arbitre.segments) || [];
    const seg = segs.find((s) => cleSegment(s) === cle);
    if (!seg) return;
    porteOuverte = cle;
    if (bouton) bouton.setAttribute("aria-expanded", "true");
    surligner(seg);
    remplirApercu(seg);
  }

  function fermerPorte(rendreFocus = false) {
    annulerGesteFort();
    const ancienneCle = porteOuverte;
    porteOuverte = null;
    const ap = $("#apercu");
    if (ap) {
      ap.hidden = true;
      ap.replaceChildren();
    }
    document.querySelectorAll(".porte").forEach((b) => b.setAttribute("aria-expanded", "false"));
    if (!ouverte) surligner(null);
    if (rendreFocus && ancienneCle !== null) {
      const btn = trouverParDataset($("#phrase"), ".porte", "segmentCle", ancienneCle);
      if (btn) btn.focus();
    }
  }

  function majStationsEnPlace(d) {
    const ordre = d.ordre_stations || Object.keys(d.stations || {});
    const conteneur = $("#stations");
    ordre.forEach((id, i) => {
      const st = d.stations[id];
      if (!st) return;
      const div = trouverParDataset(conteneur, ".station", "id", id);
      if (!div) return;
      div.dataset.etat = st.etat;
      const bouton = div.querySelector("button");
      if (!bouton) return;
      const compteur = st.erreur || st.attend || st.travaille || 0;
      const etiq = `${st.nom}, ${LIBELLE_ETAT[st.etat] || st.etat}${compteur ? ", " + compteur : ""} : ${st.ligne}`;
      bouton.setAttribute("aria-label", etiq);
      bouton.setAttribute("aria-keyshortcuts", String(i + 1));
      bouton.replaceChildren(
        glyphe(st.etat),
        h(
          "span",
          { class: "nom" },
          st.nom,
          compteur ? h("span", { class: "compteur" + (st.erreur ? " alerte" : "") }, compteur) : null
        ),
        h("span", { class: "ligne" }, st.ligne)
      );
    });
    placer();
  }

  function placer() {
    const sc = $("#scene");
    const svg = $("#anneau");
    if (!sc || !svg) return;
    svg.replaceChildren();
    const ordre =
      (vueCourante && vueCourante.ordre_stations) ||
      Array.from(document.querySelectorAll(".station")).map((e) => e.dataset.id);
    if (window.innerWidth <= 820) {
      reglesStationsCss = "";
      majFeuillePlacement();
      return;
    }
    const r = sc.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const cx = r.width / 2;
    const cy = r.height / 2;
    const rx = Math.min(r.width * 0.38, 480);
    const ry = Math.min(r.height * 0.37, 290);
    svg.setAttribute("viewBox", `0 0 ${r.width} ${r.height}`);
    svg.append(svgEl("ellipse", { class: "orbite", cx, cy, rx, ry }));

    const regles = [];
    ordre.forEach((id, i) => {
      if (!RE_STATION_ID.test(id)) return;
      const a = -Math.PI / 2 + (i * 2 * Math.PI) / ordre.length;
      const x = cx + rx * Math.cos(a);
      const y = cy + ry * Math.sin(a);
      positions[id] = { a, x, y };
      if (Number.isFinite(x) && Number.isFinite(y)) {
        regles.push(`.station[data-id="${id}"] { --station-x: ${x.toFixed(1)}px; --station-y: ${y.toFixed(1)}px; }`);
      }
    });
    reglesStationsCss = regles.join("\n");
    majFeuillePlacement();

    // Flux réels : un arc par couple (source -> cible), point animé par attributs SVG (<animateMotion>)
    const flux = (vueCourante && vueCourante.flux) || [];
    const reduit = MOUVEMENT_REDUIT();
    flux.forEach(([de, a], k) => {
      const p0 = positions[de];
      const p1 = positions[a];
      if (!p0 || !p1) return;
      const balayage = (p1.a - p0.a + 2 * Math.PI) % (2 * Math.PI) < Math.PI ? 1 : 0;
      const chemin = `M${p0.x.toFixed(1)},${p0.y.toFixed(1)} A${rx.toFixed(1)},${ry.toFixed(1)} 0 0 ${balayage} ${p1.x.toFixed(1)},${p1.y.toFixed(1)}`;
      svg.append(svgEl("path", { class: "flux", d: chemin }));
      if (!reduit) {
        const point = svgEl("circle", { class: "flux-point", r: 2.5 });
        const anim = svgEl("animateMotion", {
          dur: "2.6s",
          begin: `${(k * 0.6).toFixed(1)}s`,
          repeatCount: "indefinite",
          path: chemin,
        });
        point.append(anim);
        svg.append(point);
      }
    });
  }

  function rendreRail(d) {
    const ol = $("#rail");
    if (!ol) return;
    const actif = document.activeElement;
    const focusDansRail = Boolean(actif && ol.contains(actif));
    const cleFocusRail = focusDansRail ? actif.dataset.railCle || null : null;

    const railItems = Array.isArray(d.rail) ? d.rail : [];
    ol.replaceChildren(
      ...railItems.map((ev) => {
        const rCle = cleRail(ev);
        return h(
          "li",
          { class: ev.classe },
          h(
            "button",
            {
              type: "button",
              "data-rail-cle": rCle,
              "data-station": ev.station || "",
              "aria-current": ev.classe === "maintenant" ? "time" : null,
              onclick: () => {
                if (ev.station) {
                  const stDiv = trouverParDataset($("#stations"), ".station", "id", ev.station);
                  ouvrirLentille(ev.station, stDiv ? stDiv.querySelector("button") : null);
                } else {
                  avis(ev.quoi);
                }
              },
            },
            h("span", { class: "h" }, ev.quand),
            h("span", { class: "q" }, ev.quoi)
          )
        );
      })
    );

    if (cleFocusRail) {
      const btn = trouverParDataset(ol, "button", "railCle", cleFocusRail);
      if (btn) {
        btn.focus({ preventScroll: true });
        return;
      }
    }
    if (!focusDansRail) {
      const ici = ol.querySelector(".maintenant");
      if (ici) ol.scrollLeft = Math.max(0, ici.offsetLeft - ol.clientWidth / 2 + ici.offsetWidth / 2);
    }
  }

  // ── Formulaires d'outils intégrés dans les lentilles et la palette ───────────
  function construireFormulaireIdee({ onSucces } = {}) {
    const champ = h("input", {
      type: "text",
      class: "champ",
      name: "texte",
      maxlength: 2000,
      placeholder: "Une idée ? (Entrée pour noter)",
      "aria-label": "Noter une idée",
      required: true,
    });
    const btn = h("button", { type: "submit", class: "geste" }, "Noter");
    return h(
      "form",
      {
        class: "form-compact",
        onsubmit: async (e) => {
          e.preventDefault();
          const texte = champ.value.trim();
          if (!texte) return;
          btn.disabled = true;
          try {
            await apiRequete("/api/idees", { method: "POST", body: { texte } });
            champ.value = "";
            avis("Idée notée.");
            await rafraichirVue({ forcer: true });
            if (onSucces) onSucces();
          } catch (err) {
            avis(err.message);
          } finally {
            btn.disabled = false;
          }
        },
      },
      h("div", { class: "form-ligne" }, champ, btn)
    );
  }

  function construireFormulaireBanc({ onSucces } = {}) {
    const opts = (vueCourante && vueCourante.options_ordres) || {};
    const cartouches = opts.cartouches || [];
    const depots = opts.depots_connus || [];

    const selCartouche = h(
      "select",
      { class: "champ", name: "cartouche", required: true },
      ...cartouches.map((c) => h("option", { value: c.nom }, c.nom))
    );
    const selChallenger = h(
      "select",
      { class: "champ", name: "challenger", required: true },
      h("option", { value: "" }, "— choisir —"),
      ...depots.map((dp) => h("option", { value: dp.nom }, dp.nom))
    );
    const inputRef = h("input", { type: "text", class: "champ", name: "ref", value: "HEAD", required: true });
    const inputChampion = h("input", { type: "text", class: "champ", name: "champion", placeholder: "Champion actuel (auto)" });
    const inputPassages = h("input", { type: "number", class: "champ", name: "passages", min: 1, max: 20, value: 2, required: true });

    function syncCartouche() {
      const c = cartouches.find((x) => x.nom === selCartouche.value);
      if (!c) return;
      selChallenger.value = c.challenger_defaut || "";
      inputChampion.value = (c.champion_actuel && c.champion_actuel.variante) || "";
      inputPassages.min = String(c.passages_min || 1);
      inputPassages.max = String(c.passages_max || 20);
      inputPassages.value = String(c.passages_defaut || c.passages_min || 2);
    }
    selCartouche.addEventListener("change", syncCartouche);
    syncCartouche();

    const btn = h("button", { type: "submit", class: "geste" }, "Lancer l'expérience");
    return h(
      "form",
      {
        class: "form-compact",
        onsubmit: async (e) => {
          e.preventDefault();
          if (!selCartouche.value || !selChallenger.value) {
            avis("Choisis une cartouche et un dépôt challenger.");
            return;
          }
          const msg = `Lancer une expérience du Banc (${selCartouche.value} sur ${selChallenger.value}@${inputRef.value}) ?`;
          if (!window.confirm(msg)) return;
          btn.disabled = true;
          try {
            const params = {
              cartouche: selCartouche.value,
              challenger: selChallenger.value,
              ref: inputRef.value.trim() || "HEAD",
              passages: Number(inputPassages.value) || 2,
            };
            if (inputChampion.value.trim()) params.champion = inputChampion.value.trim();
            const res = await apiRequete("/api/ordres", { method: "POST", body: { type: "banc", params } });
            avis(`Expérience lancée (${(res.ordre && res.ordre.id) || "Banc"}).`);
            await rafraichirVue({ forcer: true });
            if (onSucces) onSucces();
          } catch (err) {
            avis(err.message);
          } finally {
            btn.disabled = false;
          }
        },
      },
      h("label", {}, "Cartouche", selCartouche),
      h("label", {}, "Challenger", selChallenger),
      h("label", {}, "Référence Git", inputRef),
      h("label", {}, "Champion (facultatif)", inputChampion),
      h("label", {}, "Passages", inputPassages),
      btn
    );
  }

  function construireFormulaireAncrer({ onSucces } = {}) {
    const autorites = (vueCourante && vueCourante.options_ordres && vueCourante.options_ordres.autorites) || ["freetsa", "digicert"];
    const sel = h("select", { class: "champ", name: "autorite" }, ...autorites.map((a) => h("option", { value: a }, a)));
    const btn = h("button", { type: "submit", class: "geste" }, "Ancrer le registre");
    return h(
      "form",
      {
        class: "form-compact",
        onsubmit: async (e) => {
          e.preventDefault();
          if (!window.confirm(`Ancrer le registre auprès de ${sel.value} ?`)) return;
          btn.disabled = true;
          try {
            const res = await apiRequete("/api/ordres", { method: "POST", body: { type: "ancrer", params: { autorite: sel.value } } });
            avis(`Ancrage lancé (${(res.ordre && res.ordre.id) || "Archives"}).`);
            await rafraichirVue({ forcer: true });
            if (onSucces) onSucces();
          } catch (err) {
            avis(err.message);
          } finally {
            btn.disabled = false;
          }
        },
      },
      h("div", { class: "form-ligne" }, sel, btn)
    );
  }

  function construireRechercheCatalogue() {
    const champ = h("input", {
      type: "search",
      class: "champ",
      placeholder: "Chercher dans le catalogue…",
      "aria-label": "Rechercher dans le catalogue des Archives",
    });
    const ul = h("ul", {});
    let min = null;
    async function chercher() {
      const q = champ.value.trim();
      if (!q) {
        ul.replaceChildren();
        return;
      }
      try {
        const res = await apiRequete(`/api/catalogue?q=${encodeURIComponent(q)}`);
        const liste = res.resultats || [];
        if (!liste.length) {
          ul.replaceChildren(h("li", {}, h("span", { class: "detail" }, "Aucun résultat.")));
          return;
        }
        ul.replaceChildren(
          ...liste.slice(0, 8).map((item) =>
            h(
              "li",
              {},
              h(
                "span",
                {},
                h("span", { class: "quoi" }, item.nom || item.id || ""),
                h("span", { class: "detail" }, item.resume || item.type || "")
              )
            )
          )
        );
      } catch (err) {
        ul.replaceChildren(h("li", {}, h("span", { class: "detail" }, err.message)));
      }
    }
    champ.addEventListener("input", () => {
      clearTimeout(min);
      min = setTimeout(chercher, 250);
    });
    return h("div", { class: "form-compact" }, champ, ul);
  }

  async function lancerVeilleAvecConfirmation() {
    if (!window.confirm("Lancer la collecte de la veille maintenant ?")) return;
    try {
      const res = await apiRequete("/api/ordres", { method: "POST", body: { type: "veille", params: {} } });
      avis(`Veille lancée (${(res.ordre && res.ordre.id) || "Longue-vue"}).`);
      await rafraichirVue({ forcer: true });
    } catch (err) {
      avis(err.message);
    }
  }

  function construireFormulaireCommande({ texteInitial = "", titreInitial = "", depotInitial = "", onSucces } = {}) {
    const depots =
      vueCourante && Array.isArray(vueCourante.depots_atelier) ? vueCourante.depots_atelier : [];

    const optionsDepot = depots.length
      ? depots.map((nom) => h("option", { value: nom }, nom))
      : [h("option", { value: "" }, "Aucun dépôt déclaré dans l'Atelier")];
    const selDepot = h("select", { class: "champ", name: "depot", required: true }, ...optionsDepot);
    if (depotInitial && depots.includes(depotInitial)) selDepot.value = depotInitial;

    const inputTitre = h("input", {
      type: "text",
      class: "champ",
      name: "titre",
      maxlength: 200,
      placeholder: "Titre court de la commande",
      required: true,
    });
    if (titreInitial) inputTitre.value = titreInitial;

    const champDemande = h("textarea", {
      class: "champ",
      name: "texte",
      rows: 4,
      maxlength: 10000,
      placeholder: "Décris la demande…",
      required: true,
    });
    if (texteInitial) champDemande.value = texteInitial;

    const caseRapide = h("input", { type: "checkbox", name: "rapide" });
    const btn = h("button", { type: "submit", class: "geste" }, "Passer la commande");
    if (!depots.length) btn.disabled = true;

    return h(
      "form",
      {
        class: "form-compact",
        onsubmit: async (e) => {
          e.preventDefault();
          const depot = selDepot.value.trim();
          const titre = inputTitre.value.trim();
          const texte = champDemande.value.trim();
          const rapide = Boolean(caseRapide.checked);
          if (!depot || !titre || !texte) {
            avis("Renseigne le dépôt, le titre et la demande.");
            return;
          }
          btn.disabled = true;
          try {
            await apiRequete("/api/commandes", {
              method: "POST",
              body: { depot, titre, texte, rapide },
            });
            inputTitre.value = "";
            champDemande.value = "";
            caseRapide.checked = false;
            avis(`Commande passée (« ${titre} »).`);
            await rafraichirVue({ forcer: true });
            if (onSucces) onSucces();
          } catch (err) {
            avis(err.message);
          } finally {
            btn.disabled = !depots.length;
          }
        },
      },
      h("label", {}, "Dépôt", selDepot),
      h("label", {}, "Titre", inputTitre),
      h("label", {}, "Demande", champDemande),
      h("label", { class: "case-ligne" }, caseRapide, h("span", {}, "Petite tâche (voie rapide)")),
      btn
    );
  }

  function construireFormulaireRemarque(geste, { onSucces } = {}) {
    const champ = h("textarea", {
      class: "champ",
      name: "remarque",
      rows: 4,
      maxlength: 5000,
      placeholder: "Précise ta remarque pour l'Atelier…",
      required: true,
    });
    const libelleBtn = geste.action === "corriger_spec" ? "Envoyer la correction" : "Renvoyer la commande";
    const btn = h("button", { type: "submit", class: "geste" }, libelleBtn);
    return h(
      "form",
      {
        class: "form-compact",
        onsubmit: async (e) => {
          e.preventDefault();
          const remarque = champ.value.trim();
          if (!remarque) return;
          btn.disabled = true;
          try {
            await apiRequete(geste.url, {
              method: "POST",
              body: { ...(geste.payload || {}), remarque },
            });
            avis(geste.action === "corriger_spec" ? "Correction de spec demandée." : "Commande renvoyée.");
            await rafraichirVue({ forcer: true });
            if (onSucces) onSucces();
          } catch (err) {
            avis(err.message);
          } finally {
            btn.disabled = false;
          }
        },
      },
      h("label", {}, "Remarque", champ),
      btn
    );
  }

  function outilsStation(id) {
    if (id === "longue-vue") {
      return h(
        "div",
        { class: "lentille-geste" },
        h(
          "button",
          {
            type: "button",
            class: "geste",
            "data-focus-cle": "lentille:longue-vue:outil:veille",
            onclick: (e) => {
              if (!e || !e.isTrusted) return;
              lancerVeilleAvecConfirmation();
            },
          },
          "Lancer la veille"
        )
      );
    }
    if (id === "atelier") {
      if (vueCourante && vueCourante.atelier_disponible) {
        return h(
          "div",
          { class: "lentille-outil" },
          h(
            "details",
            { class: "lentille-outil-details" },
            h("summary", {}, "Passer une commande"),
            construireFormulaireCommande()
          ),
          construireFormulaireIdee()
        );
      }
      return h("div", { class: "lentille-outil" }, construireFormulaireIdee());
    }
    if (id === "banc") {
      return h(
        "details",
        { class: "lentille-outil" },
        h("summary", {}, "Lancer une expérience du Banc"),
        construireFormulaireBanc()
      );
    }
    if (id === "archives") {
      return h(
        "div",
        { class: "lentille-outil" },
        construireRechercheCatalogue(),
        h("details", { class: "lentille-outil" }, h("summary", {}, "Ancrer le registre"), construireFormulaireAncrer())
      );
    }
    return null;
  }

  // ── Lentille : station ouverte sur place (clé métier = station id) ───────────
  function construireListeItemsLentille(id, st) {
    const pref = `lentille:${id}`;
    if (st.items && st.items.length) {
      return h("ul", { class: "lentille-items" }, ...st.items.map((it) => ligneItem(it, { prefixeFocus: pref })));
    }
    return h("p", { class: "vide lentille-items" }, "Rien ici pour l'instant.");
  }

  function ouvrirLentille(id, bouton) {
    if (!vueCourante || !vueCourante.stations[id] || !RE_STATION_ID.test(id)) return;
    if (ouverte === id) {
      fermerLentille(true);
      return;
    }
    fermerLentille(false);
    fermerPorte(false);
    ouverte = id;
    declencheurStationId = id;
    const stDiv = trouverParDataset($("#stations"), ".station", "id", id);
    declencheur = bouton || (stDiv ? stDiv.querySelector("button") : null);
    const st = vueCourante.stations[id];

    const aGesteFort =
      Boolean(st.geste && st.geste.fort) ||
      (st.items || []).some((it) => (it.geste && it.geste.fort) || (it.gestes || []).some((g) => g.fort));

    const l = h(
      "section",
      { class: "lentille ouvre", role: "dialog", "aria-label": st.nom, tabindex: "-1", "data-station-id": id },
      h("h2", {}, st.nom),
      h("p", { class: "role" }, st.role),
      construireListeItemsLentille(id, st),
      st.geste
        ? h(
            "div",
            { class: "lentille-geste lentille-geste-station" },
            gesteBouton(st.geste, cleGeste(st.geste, `lentille:${id}:station`))
          )
        : null,
      outilsStation(id),
      h(
        "div",
        { class: "bas" },
        h(
          "span",
          { class: "lentille-etat" },
          (LIBELLE_ETAT[st.etat] || st.etat) + (aGesteFort ? " · gestes forts : maintenir" : "")
        ),
        h(
          "button",
          {
            type: "button",
            "data-focus-cle": `lentille:${id}:fermer`,
            onclick: () => fermerLentille(true),
          },
          "Fermer (Échap)"
        )
      )
    );

    const sc = $("#scene");
    if (window.innerWidth > 820 && positions[id]) {
      const p = positions[id];
      const W = Math.min(400, window.innerWidth * 0.9);
      const r = sc.getBoundingClientRect();
      const x = Math.min(Math.max(p.x - W / 2, 16), r.width - W - 16);
      let y = p.y + 34;
      if (y + 280 > r.height) y = Math.max(16, p.y - 320);
      const ox = p.x - x;
      const oy = y > p.y ? "0px" : "100%";
      if (Number.isFinite(x) && Number.isFinite(y) && Number.isFinite(ox)) {
        regleLentilleCss = `.lentille[data-station-id="${id}"] { --lentille-x: ${x.toFixed(1)}px; --lentille-y: ${y.toFixed(1)}px; --ox: ${ox.toFixed(1)}px; --oy: ${oy}; }`;
      } else {
        regleLentilleCss = "";
      }
      majFeuillePlacement();
      sc.append(l);
      $("#centre").classList.add("efface");
    } else {
      regleLentilleCss = "";
      majFeuillePlacement();
      if (declencheur) {
        const conteneurSt = declencheur.closest(".station");
        if (conteneurSt) conteneurSt.after(l);
      }
    }
    sc.classList.add("sourdine");
    document.querySelectorAll(".station").forEach((el) => el.classList.toggle("concernee", el.dataset.id === id));
    l.focus();
  }

  function majLentilleOuverte(d) {
    if (!ouverte) return;
    const l = document.querySelector(".lentille");
    const st = d.stations && d.stations[ouverte];
    if (!l || !st) {
      fermerLentille(false);
      return;
    }
    // Ne jamais écraser si l'utilisateur saisit dans un champ de la lentille
    const actif = document.activeElement;
    if (actif && l.contains(actif) && /^(INPUT|TEXTAREA|SELECT)$/.test(actif.tagName)) {
      return;
    }

    const focusSurLentille = actif === l;
    const cleFocusLentille = actif && l.contains(actif) ? actif.dataset.focusCle || null : null;

    annulerGesteFort();
    const ancienItems = l.querySelector(".lentille-items");
    if (ancienItems) {
      ancienItems.replaceWith(construireListeItemsLentille(ouverte, st));
    }
    const ancienGeste = l.querySelector(".lentille-geste-station");
    if (st.geste) {
      const nouveau = h(
        "div",
        { class: "lentille-geste lentille-geste-station" },
        gesteBouton(st.geste, cleGeste(st.geste, `lentille:${ouverte}:station`))
      );
      if (ancienGeste) ancienGeste.replaceWith(nouveau);
      else l.querySelector(".lentille-items")?.after(nouveau);
    } else if (ancienGeste) {
      ancienGeste.remove();
    }

    const etatSpan = l.querySelector(".lentille-etat");
    if (etatSpan) {
      const aGesteFort =
        Boolean(st.geste && st.geste.fort) ||
        (st.items || []).some((it) => (it.geste && it.geste.fort) || (it.gestes || []).some((g) => g.fort));
      etatSpan.textContent =
        (LIBELLE_ETAT[st.etat] || st.etat) + (aGesteFort ? " · gestes forts : maintenir" : "");
    }

    if (cleFocusLentille) {
      const cible = trouverParDataset(l, "[data-focus-cle]", "focusCle", cleFocusLentille);
      if (cible) cible.focus();
      else l.focus();
    } else if (focusSurLentille) {
      l.focus();
    }
  }

  function fermerLentille(rendreFocus = true) {
    annulerGesteFort();
    const l = document.querySelector(".lentille");
    if (l) l.remove();
    regleLentilleCss = "";
    majFeuillePlacement();
    const centre = $("#centre");
    if (centre) centre.classList.remove("efface");
    const sc = $("#scene");
    if (sc && porteOuverte === null) sc.classList.remove("sourdine");
    const d = declencheur;
    const sid = declencheurStationId;
    ouverte = null;
    declencheur = null;
    declencheurStationId = null;
    if (rendreFocus) {
      if (d && document.contains(d)) {
        d.focus();
      } else if (sid) {
        const stDiv = trouverParDataset($("#stations"), ".station", "id", sid);
        const btn = stDiv ? stDiv.querySelector("button") : null;
        if (btn) btn.focus();
      }
    }
  }

  // ── Palette ⌘K : verbes, objets, feuille de route et panneaux d'action ───────
  let resultats = [];
  let choix = 0;

  function entreesPalette() {
    const d = vueCourante;
    const verbes = [];
    if (d && d.atelier_disponible) {
      verbes.push([
        "Passer une commande",
        "Atelier",
        () => ouvrirPanneauPalette("Passer une commande", construireFormulaireCommande({ onSucces: fermerPalette })),
      ]);
    }
    verbes.push(
      ["Noter une idée", "Atelier · idées", () => ouvrirPanneauPalette("Noter une idée", construireFormulaireIdee({ onSucces: fermerPalette }))],
      ["Lancer la veille", "Longue-vue", lancerVeilleAvecConfirmation],
      ["Lancer une expérience", "Banc d'essai", () => ouvrirPanneauPalette("Lancer une expérience du Banc", construireFormulaireBanc({ onSucces: fermerPalette }))],
      ["Ancrer le registre", "Archives", () => ouvrirPanneauPalette("Ancrer le registre", construireFormulaireAncrer({ onSucces: fermerPalette }))],
      ["Chercher au catalogue", "Archives", () => ouvrirPanneauPalette("Catalogue des Archives", construireRechercheCatalogue())],
      ["Feuille de route", "vue", montrerFeuille]
    );
    if (!d) return verbes;

    const objets = [];
    (d.ordre_stations || []).forEach((id) => {
      const st = d.stations[id];
      if (!st) return;
      const ouvrirSt = () => {
        const stDiv = trouverParDataset($("#stations"), ".station", "id", id);
        ouvrirLentille(id, stDiv ? stDiv.querySelector("button") : null);
      };
      objets.push([`Aller à ${st.nom}`, "station", ouvrirSt]);
      (st.items || []).forEach((it) => {
        objets.push([it.quoi, st.nom, ouvrirSt]);
      });
    });
    return [...verbes, ...objets];
  }

  function norm(texte) {
    return String(texte || "")
      .toLowerCase()
      .normalize("NFD")
      .replace(/\p{M}/gu, "");
  }

  function filtrer() {
    const q = norm($("#recherche").value);
    resultats = entreesPalette()
      .filter(([a, b]) => norm(a + " " + b).includes(q))
      .slice(0, 12);
    choix = Math.min(choix, Math.max(resultats.length - 1, 0));
    const ul = $("#resultats");
    ul.replaceChildren(
      ...resultats.map(([a, b], i) =>
        h(
          "li",
          {
            id: "res-" + i,
            role: "option",
            "aria-selected": String(i === choix),
            onclick: () => executerPalette(i),
            onmousemove: () => {
              if (choix !== i) {
                choix = i;
                marquer();
              }
            },
          },
          h("span", {}, a),
          h("span", { class: "s" }, b)
        )
      )
    );
    marquer();
  }

  function marquer() {
    document.querySelectorAll("#resultats li").forEach((li, i) => li.setAttribute("aria-selected", String(i === choix)));
    $("#recherche").setAttribute("aria-activedescendant", resultats.length ? "res-" + choix : "");
    const actif = document.getElementById("res-" + choix);
    if (actif && typeof actif.scrollIntoView === "function") actif.scrollIntoView({ block: "nearest" });
  }

  function executerPalette(i) {
    const fn = resultats[i] && resultats[i][2];
    fermerPalette();
    if (fn) fn();
  }

  function ouvrirPalette() {
    declencheur = document.activeElement;
    const p = $("#palette");
    $("#feuille").hidden = true;
    $("#palette-panneau").hidden = true;
    $("#resultats").hidden = false;
    $("#recherche").hidden = false;
    $("#recherche").value = "";
    choix = 0;
    filtrer();
    if (!p.open) p.showModal();
    $("#recherche").focus();
  }

  function fermerPalette() {
    const p = $("#palette");
    if (p && p.open) p.close();
  }

  function ouvrirPanneauPalette(titre, contenu) {
    const p = $("#palette");
    const panneau = $("#palette-panneau");
    declencheur = declencheur || document.activeElement;
    $("#feuille").hidden = true;
    $("#resultats").hidden = true;
    $("#recherche").hidden = true;
    panneau.replaceChildren(
      h("h3", {}, titre),
      contenu,
      h(
        "div",
        { class: "bas-panneau" },
        h("span", {}, "Échap pour fermer"),
        h("button", { type: "button", onclick: fermerPalette }, "Fermer")
      )
    );
    panneau.hidden = false;
    if (!p.open) p.showModal();
    const premierChamp = panneau.querySelector("input, textarea, select, button");
    if (premierChamp) premierChamp.focus();
  }

  function ouvrirPanneauTexte(titre, texteBrut) {
    ouvrirPanneauPalette(titre, h("pre", { class: "texte-brut" }, texteBrut));
  }

  function montrerFeuille() {
    const f = $("#feuille");
    const etapes = (vueCourante && vueCourante.feuille_de_route) || [];
    f.replaceChildren(
      h(
        "ul",
        {},
        ...etapes.map((et) =>
          h(
            "li",
            { "aria-current": et.statut === "maintenant" ? "step" : null },
            h("span", {}, `${et.numero} : ${et.nom}`),
            h("span", { class: "s" }, et.statut)
          )
        )
      )
    );
    $("#resultats").hidden = true;
    $("#recherche").hidden = true;
    $("#palette-panneau").hidden = true;
    f.hidden = false;
    const p = $("#palette");
    if (!p.open) p.showModal();
  }

  const paletteEl = $("#palette");
  if (paletteEl) {
    paletteEl.addEventListener("close", () => {
      if (declencheur && document.contains(declencheur)) declencheur.focus();
    });
    paletteEl.addEventListener("click", (e) => {
      if (e.target === paletteEl) fermerPalette();
    });
  }

  const rechercheEl = $("#recherche");
  if (rechercheEl) {
    rechercheEl.addEventListener("input", () => {
      choix = 0;
      filtrer();
    });
    rechercheEl.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") {
        choix = Math.min(choix + 1, Math.max(resultats.length - 1, 0));
        marquer();
        e.preventDefault();
      } else if (e.key === "ArrowUp") {
        choix = Math.max(choix - 1, 0);
        marquer();
        e.preventDefault();
      } else if (e.key === "Enter") {
        executerPalette(choix);
        e.preventDefault();
      }
    });
  }

  // ── Clavier global ───────────────────────────────────────────────────────────
  document.addEventListener("keydown", (e) => {
    const tag = document.activeElement ? document.activeElement.tagName : "";
    const saisie =
      /^(INPUT|TEXTAREA|SELECT)$/.test(tag) || Boolean(document.activeElement && document.activeElement.isContentEditable);
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if (paletteEl && paletteEl.open) fermerPalette();
      else ouvrirPalette();
      return;
    }
    if (paletteEl && paletteEl.open) return;
    if (e.key === "Escape") {
      if (estGesteFortEnCours()) {
        annulerGesteFort();
        return;
      }
      if (ouverte) fermerLentille(true);
      else if (porteOuverte !== null) fermerPorte(true);
      return;
    }
    if (saisie || e.metaKey || e.ctrlKey || e.altKey) return;
    if (/^[1-7]$/.test(e.key) && vueCourante) {
      const id = vueCourante.ordre_stations[Number(e.key) - 1];
      if (id) {
        const stDiv = trouverParDataset($("#stations"), ".station", "id", id);
        ouvrirLentille(id, stDiv ? stDiv.querySelector("button") : null);
      }
    }
    if (e.key === "Enter" && document.activeElement === document.body) {
      const premierePorte = document.querySelector(".porte");
      if (premierePorte && premierePorte.dataset.segmentCle) {
        basculerPorte(premierePorte.dataset.segmentCle, premierePorte);
      }
    }
  });

  // ── Rafraîchissement /api/vue toutes les 10 s (un seul en vol, génération vérifiée) ──
  function appliquerVue(d) {
    if (requetesTouchIdEnCours > 0 || estGesteFortEnCours()) return;
    annulerGesteFort();
    vueCourante = d;
    if ($("#horloge")) $("#horloge").textContent = d.horloge || "";
    if ($("#livre")) $("#livre").textContent = d.livre || "";
    rendrePhrase(d);
    majStationsEnPlace(d);
    rendreRail(d);
    majLentilleOuverte(d);
    verifierNouvellesApprobations(d.approbations_ids);
  }

  async function rafraichirVue({ forcer = false } = {}) {
    if (requetesTouchIdEnCours > 0 || estGesteFortEnCours()) return;
    if (controleurRafraichissement !== null) {
      if (!forcer) return;
      annulerRafraichissementEnCours();
    }
    const gen = ++generationRafraichissement;
    const controleur = new AbortController();
    controleurRafraichissement = controleur;
    try {
      const d = await apiRequete("/api/vue", { signal: controleur.signal });
      if (controleur.signal.aborted) return;
      if (gen !== generationRafraichissement || gen <= generationAppliquee) return;
      if (requetesTouchIdEnCours > 0 || estGesteFortEnCours()) return;
      generationAppliquee = gen;
      appliquerVue(d);
    } catch (_err) {
      // Silencieux en cas d'annulation (AbortError) ou d'arrêt temporaire du serveur local
    } finally {
      if (controleurRafraichissement === controleur) {
        controleurRafraichissement = null;
      }
    }
  }

  // Branchement initial sur les boutons déjà rendus côté serveur
  document.querySelectorAll(".station").forEach((div) => {
    const id = div.dataset.id;
    const btn = div.querySelector("button");
    if (btn && id) {
      btn.addEventListener("click", () => ouvrirLentille(id, btn));
    }
  });

  const btnPalette = $("#ouvrir-palette");
  if (btnPalette) btnPalette.addEventListener("click", ouvrirPalette);

  let attenteResize = null;
  window.addEventListener("resize", () => {
    clearTimeout(attenteResize);
    attenteResize = setTimeout(() => {
      if (estGesteFortEnCours() || requetesTouchIdEnCours > 0) return;
      const o = ouverte;
      fermerLentille(false);
      placer();
      if (o) {
        const stDiv = trouverParDataset($("#stations"), ".station", "id", o);
        ouvrirLentille(o, stDiv ? stDiv.querySelector("button") : null);
      }
    }, 120);
  });

  // Placement immédiat de l'anneau sur le rendu serveur, puis hydratation et polling 10 s
  placer();
  rafraichirVue({ forcer: true });
  setInterval(() => rafraichirVue({ forcer: false }), 10000);
})();
