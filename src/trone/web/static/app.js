"use strict";

/* Trône de la Forge v0.2 — phrase-instrument, anneau, lentilles, rail, palette ⌘K.
 * Aucun HTML brut injecté (DOM construit exclusivement via textContent / createElement).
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
      el.setAttribute(k, String(v));
    }
    return el;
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

  // ── État client ──────────────────────────────────────────────────────────────
  let vueCourante = null;
  let ouverte = null;
  let porteOuverte = null;
  let declencheur = null;
  let positions = {};
  let requetesTouchIdEnCours = 0;
  let minuteurAvis = null;
  let cartesInitialisees = false;
  const cartesConnues = new Set();

  // ── API JSON protégée (X-Trone-CSRF + same-origin) ───────────────────────────
  async function apiRequete(url, { method = "GET", body = null, touchId = false } = {}) {
    const headers = {};
    if (CSRF) headers["X-Trone-CSRF"] = CSRF;
    if (body !== null) headers["Content-Type"] = "application/json";

    if (touchId) {
      requetesTouchIdEnCours += 1;
      majBandeauTouchId();
    }
    try {
      const resp = await fetch(url, {
        method,
        headers,
        body: body !== null ? JSON.stringify(body) : undefined,
        credentials: "same-origin",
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
        majBandeauTouchId();
      }
    }
  }

  function majBandeauTouchId() {
    const bandeau = $("#bandeau-touch-id");
    if (bandeau) bandeau.hidden = requetesTouchIdEnCours === 0;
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
      }
      await rafraichirVue();
    } catch (err) {
      avis(err.message);
      await rafraichirVue();
    } finally {
      if (bouton) bouton.disabled = false;
    }
  }

  /* Geste fort : maintenir 350 ms, puis appel protégé Touch ID ; geste simple : 1 clic */
  function gesteBouton(geste) {
    const fort = Boolean(geste.fort);
    const b = h(
      "button",
      {
        type: "button",
        class: "geste" + (fort ? " fort" : ""),
        title: fort ? "Maintenir 350 ms pour confirmer, puis Touch ID" : null,
        "aria-describedby": fort ? "indice-fort" : null,
      },
      h("span", {}, geste.libelle)
    );
    if (!fort) {
      b.addEventListener("click", () => executerGeste(geste, b));
      return b;
    }
    let timer = null;
    const debut = (e) => {
      if (b.disabled) return;
      if (e.type === "keydown") {
        if (e.repeat || (e.key !== "Enter" && e.key !== " ")) return;
        e.preventDefault();
      }
      b.classList.add("tient");
      clearTimeout(timer);
      timer = setTimeout(() => {
        b.classList.remove("tient");
        timer = null;
        executerGeste(geste, b);
      }, 350);
    };
    const fin = () => {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
      b.classList.remove("tient");
    };
    b.addEventListener("pointerdown", debut);
    b.addEventListener("keydown", debut);
    ["pointerup", "pointerleave", "pointercancel", "keyup", "blur"].forEach((ev) => b.addEventListener(ev, fin));
    return b;
  }

  function ligneItem(item, { maxGestes = 3 } = {}) {
    const meta = item.meta || {};
    const quoiEl = meta.url_externe
      ? h("a", { class: "lien-externe quoi", href: meta.url_externe, target: "_blank", rel: "noopener noreferrer" }, item.quoi)
      : h("span", { class: "quoi" }, item.quoi);
    const listeGestes = Array.isArray(item.gestes) && item.gestes.length ? item.gestes.slice(0, maxGestes) : item.geste ? [item.geste] : [];
    const actionsEl = listeGestes.length
      ? h("span", { class: "actions-ligne" }, ...listeGestes.map((g) => gesteBouton(g)))
      : null;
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
    const focusEtaitPorte = document.activeElement && document.activeElement.classList.contains("porte");
    const indexFocus = focusEtaitPorte ? Number(document.activeElement.dataset.segmentIndex) : null;

    p.replaceChildren();
    const segs = (d.arbitre && d.arbitre.segments) || [];
    segs.forEach((seg, i) => {
      const estOuverte = porteOuverte === i;
      const b = h(
        "button",
        {
          type: "button",
          class: "porte" + (seg.type === "blocage" ? " alerte" : ""),
          "data-segment-index": i,
          "data-station": seg.station,
          "aria-expanded": String(estOuverte),
          "aria-controls": "apercu",
          onclick: () => basculerPorte(i, b),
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
      if (porteOuverte < segs.length) {
        remplirApercu(segs[porteOuverte]);
        surligner(segs[porteOuverte]);
      } else {
        fermerPorte(false);
      }
    }
    if (indexFocus !== null && indexFocus < segs.length) {
      const btn = p.querySelector(`.porte[data-segment-index="${indexFocus}"]`);
      if (btn) btn.focus();
    }
  }

  function remplirApercu(seg) {
    const ap = $("#apercu");
    if (!ap || !vueCourante) return;
    const st = vueCourante.stations[seg.station];
    if (!st) return;
    const enfants = (st.items || []).slice(0, 4).map((it) => ligneItem(it, { maxGestes: 2 }));
    if (st.geste) {
      enfants.push(h("li", {}, h("span", { class: "quoi" }, st.nom), gesteBouton(st.geste)));
    }
    if (!enfants.length) {
      enfants.push(h("li", {}, h("span", { class: "detail" }, "Rien à afficher ici pour l'instant.")));
    }
    ap.replaceChildren(...enfants);
    ap.hidden = false;
  }

  function basculerPorte(i, bouton) {
    if (!vueCourante) return;
    if (porteOuverte === i) {
      fermerPorte(false);
      return;
    }
    fermerLentille(false);
    fermerPorte(false);
    porteOuverte = i;
    bouton.setAttribute("aria-expanded", "true");
    const seg = vueCourante.arbitre.segments[i];
    if (!seg) return;
    surligner(seg);
    remplirApercu(seg);
  }

  function fermerPorte(rendreFocus = false) {
    const ancienne = porteOuverte;
    porteOuverte = null;
    const ap = $("#apercu");
    if (ap) ap.hidden = true;
    document.querySelectorAll(".porte").forEach((b) => b.setAttribute("aria-expanded", "false"));
    if (!ouverte) surligner(null);
    if (rendreFocus && ancienne !== null) {
      const btn = document.querySelector(`.porte[data-segment-index="${ancienne}"]`);
      if (btn) btn.focus();
    }
  }

  function majStationsEnPlace(d) {
    const ordre = d.ordre_stations || Object.keys(d.stations || {});
    ordre.forEach((id, i) => {
      const st = d.stations[id];
      if (!st) return;
      const div = document.querySelector(`.station[data-id="${id}"]`);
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
        h("span", { class: "nom" }, st.nom, compteur ? h("span", { class: "compteur" + (st.erreur ? " alerte" : "") }, compteur) : null),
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
    const ordre = (vueCourante && vueCourante.ordre_stations) || Array.from(document.querySelectorAll(".station")).map((e) => e.dataset.id);
    if (window.innerWidth <= 820) {
      document.querySelectorAll(".station").forEach((el) => {
        el.style.left = "";
        el.style.top = "";
      });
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

    ordre.forEach((id, i) => {
      const a = -Math.PI / 2 + (i * 2 * Math.PI) / ordre.length;
      positions[id] = { a, x: cx + rx * Math.cos(a), y: cy + ry * Math.sin(a) };
      const el = document.querySelector(`.station[data-id="${id}"]`);
      if (el) {
        el.style.left = positions[id].x + "px";
        el.style.top = positions[id].y + "px";
      }
    });

    // Flux réels : un arc par couple (source -> cible), point animé GPU
    const flux = (vueCourante && vueCourante.flux) || [];
    const reduit = MOUVEMENT_REDUIT();
    flux.forEach(([de, a], k) => {
      const p0 = positions[de];
      const p1 = positions[a];
      if (!p0 || !p1) return;
      const balayage = (p1.a - p0.a + 2 * Math.PI) % (2 * Math.PI) < Math.PI ? 1 : 0;
      const chemin = `M${p0.x},${p0.y} A${rx},${ry} 0 0 ${balayage} ${p1.x},${p1.y}`;
      svg.append(svgEl("path", { class: "flux", d: chemin }));
      if (!reduit) {
        const point = svgEl("circle", { class: "flux-point", r: 2.5 });
        point.style.offsetPath = `path("${chemin}")`;
        if (typeof point.animate === "function") {
          point.animate([{ offsetDistance: "0%" }, { offsetDistance: "100%" }], {
            duration: 2600,
            iterations: Infinity,
            delay: k * 600,
          });
        }
        svg.append(point);
      }
    });
  }

  function rendreRail(d) {
    const ol = $("#rail");
    if (!ol) return;
    const focusStation = document.activeElement && document.activeElement.closest("#rail") ? document.activeElement.dataset.station : null;
    const railItems = Array.isArray(d.rail) ? d.rail : [];
    ol.replaceChildren(
      ...railItems.map((ev) =>
        h(
          "li",
          { class: ev.classe },
          h(
            "button",
            {
              type: "button",
              "data-station": ev.station || "",
              "aria-current": ev.classe === "maintenant" ? "time" : null,
              onclick: () => {
                if (ev.station) {
                  const btn = document.querySelector(`.station[data-id="${ev.station}"] button`);
                  ouvrirLentille(ev.station, btn);
                } else {
                  avis(ev.quoi);
                }
              },
            },
            h("span", { class: "h" }, ev.quand),
            h("span", { class: "q" }, ev.quoi)
          )
        )
      )
    );
    if (!focusStation) {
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
            await rafraichirVue();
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
            await rafraichirVue();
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
            await rafraichirVue();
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
      await rafraichirVue();
    } catch (err) {
      avis(err.message);
    }
  }

  function outilsStation(id) {
    if (id === "longue-vue") {
      return h(
        "div",
        { class: "lentille-geste" },
        h("button", { type: "button", class: "geste", onclick: lancerVeilleAvecConfirmation }, "Lancer la veille")
      );
    }
    if (id === "atelier") {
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

  // ── Lentille : station ouverte sur place ─────────────────────────────────────
  function construireListeItemsLentille(st) {
    if (st.items && st.items.length) {
      return h("ul", { class: "lentille-items" }, ...st.items.map((it) => ligneItem(it)));
    }
    return h("p", { class: "vide lentille-items" }, "Rien ici pour l'instant.");
  }

  function ouvrirLentille(id, bouton) {
    if (!vueCourante || !vueCourante.stations[id]) return;
    if (ouverte === id) {
      fermerLentille(true);
      return;
    }
    fermerLentille(false);
    fermerPorte(false);
    ouverte = id;
    declencheur = bouton || document.querySelector(`.station[data-id="${id}"] button`);
    const st = vueCourante.stations[id];

    const aGesteFort =
      Boolean(st.geste && st.geste.fort) ||
      (st.items || []).some((it) => (it.geste && it.geste.fort) || (it.gestes || []).some((g) => g.fort));

    const l = h(
      "section",
      { class: "lentille ouvre", role: "dialog", "aria-label": st.nom, tabindex: "-1", "data-station-id": id },
      h("h2", {}, st.nom),
      h("p", { class: "role" }, st.role),
      construireListeItemsLentille(st),
      st.geste ? h("div", { class: "lentille-geste lentille-geste-station" }, gesteBouton(st.geste)) : null,
      outilsStation(id),
      h(
        "div",
        { class: "bas" },
        h("span", { class: "lentille-etat" }, (LIBELLE_ETAT[st.etat] || st.etat) + (aGesteFort ? " · gestes forts : maintenir" : "")),
        h("button", { type: "button", onclick: () => fermerLentille(true) }, "Fermer (Échap)")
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
      l.style.left = x + "px";
      l.style.top = y + "px";
      l.style.setProperty("--ox", p.x - x + "px");
      l.style.setProperty("--oy", y > p.y ? "0px" : "100%");
      sc.append(l);
      $("#centre").classList.add("efface");
    } else if (declencheur) {
      declencheur.closest(".station").after(l);
    }
    sc.classList.add("sourdine");
    document.querySelectorAll(".station").forEach((el) => el.classList.toggle("concernee", el.dataset.id === id));
    l.focus();
  }

  function majLentilleOuverte(d) {
    if (!ouverte) return;
    const l = document.querySelector(".lentille");
    const st = d.stations && d.stations[ouverte];
    if (!l || !st) return;
    // Ne jamais écraser si l'utilisateur saisit dans un champ de la lentille
    const actif = document.activeElement;
    if (actif && l.contains(actif) && /^(INPUT|TEXTAREA|SELECT)$/.test(actif.tagName)) {
      return;
    }
    const ancienItems = l.querySelector(".lentille-items");
    if (ancienItems) {
      ancienItems.replaceWith(construireListeItemsLentille(st));
    }
    const ancienGeste = l.querySelector(".lentille-geste-station");
    if (st.geste) {
      const nouveau = h("div", { class: "lentille-geste lentille-geste-station" }, gesteBouton(st.geste));
      if (ancienGeste) ancienGeste.replaceWith(nouveau);
      else l.querySelector(".lentille-items")?.after(nouveau);
    } else if (ancienGeste) {
      ancienGeste.remove();
    }
  }

  function fermerLentille(rendreFocus = true) {
    const l = document.querySelector(".lentille");
    if (l) l.remove();
    const centre = $("#centre");
    if (centre) centre.classList.remove("efface");
    const sc = $("#scene");
    if (sc && porteOuverte === null) sc.classList.remove("sourdine");
    const d = declencheur;
    ouverte = null;
    declencheur = null;
    if (rendreFocus && d && document.contains(d)) d.focus();
  }

  // ── Palette ⌘K : verbes, objets, feuille de route et panneaux d'action ───────
  let resultats = [];
  let choix = 0;

  function entreesPalette() {
    const d = vueCourante;
    const verbes = [
      ["Noter une idée", "Atelier · idées", () => ouvrirPanneauPalette("Noter une idée", construireFormulaireIdee({ onSucces: fermerPalette }))],
      ["Lancer la veille", "Longue-vue", lancerVeilleAvecConfirmation],
      ["Lancer une expérience", "Banc d'essai", () => ouvrirPanneauPalette("Lancer une expérience du Banc", construireFormulaireBanc({ onSucces: fermerPalette }))],
      ["Ancrer le registre", "Archives", () => ouvrirPanneauPalette("Ancrer le registre", construireFormulaireAncrer({ onSucces: fermerPalette }))],
      ["Chercher au catalogue", "Archives", () => ouvrirPanneauPalette("Catalogue des Archives", construireRechercheCatalogue())],
      ["Feuille de route", "vue", montrerFeuille],
    ];
    if (!d) return verbes;

    const objets = [];
    (d.ordre_stations || []).forEach((id) => {
      const st = d.stations[id];
      if (!st) return;
      objets.push([`Aller à ${st.nom}`, "station", () => ouvrirLentille(id, document.querySelector(`.station[data-id="${id}"] button`))]);
      (st.items || []).forEach((it) => {
        objets.push([it.quoi, st.nom, () => ouvrirLentille(id, document.querySelector(`.station[data-id="${id}"] button`))]);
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
    const premierChamp = panneau.querySelector("input, select, button");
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
    const saisie = /^(INPUT|TEXTAREA|SELECT)$/.test(tag) || Boolean(document.activeElement && document.activeElement.isContentEditable);
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if (paletteEl && paletteEl.open) fermerPalette();
      else ouvrirPalette();
      return;
    }
    if (paletteEl && paletteEl.open) return;
    if (e.key === "Escape") {
      if (ouverte) fermerLentille(true);
      else if (porteOuverte !== null) fermerPorte(true);
      return;
    }
    if (saisie || e.metaKey || e.ctrlKey || e.altKey) return;
    if (/^[1-7]$/.test(e.key) && vueCourante) {
      const id = vueCourante.ordre_stations[Number(e.key) - 1];
      if (id) ouvrirLentille(id, document.querySelector(`.station[data-id="${id}"] button`));
    }
    if (e.key === "Enter" && document.activeElement === document.body) {
      document.querySelector(".porte")?.click();
    }
  });

  // ── Rafraîchissement /api/vue toutes les 10 s (sans perdre état ni focus) ────
  function appliquerVue(d) {
    vueCourante = d;
    if ($("#horloge")) $("#horloge").textContent = d.horloge || "";
    if ($("#livre")) $("#livre").textContent = d.livre || "";
    rendrePhrase(d);
    majStationsEnPlace(d);
    rendreRail(d);
    majLentilleOuverte(d);
    verifierNouvellesApprobations(d.approbations_ids);
  }

  async function rafraichirVue() {
    if (requetesTouchIdEnCours > 0) return;
    try {
      const d = await apiRequete("/api/vue");
      appliquerVue(d);
    } catch (_err) {
      // Silencieux en cas d'arrêt temporaire du serveur local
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
      const o = ouverte;
      fermerLentille(false);
      placer();
      if (o) ouvrirLentille(o, document.querySelector(`.station[data-id="${o}"] button`));
    }, 120);
  });

  // Placement immédiat de l'anneau sur le rendu serveur, puis hydratation et polling 10 s
  placer();
  rafraichirVue();
  setInterval(rafraichirVue, 10000);
})();
