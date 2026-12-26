"use strict";

/* Trône de la Forge v0.4 — phrase-instrument, anneau, lentilles, rail, palette ⌘K, panneau assistant.
 * Aucun HTML brut injecté (DOM construit exclusivement via textContent / createElement).
 * Aucun attribut de présentation en ligne (placement par CSSStyleSheet / adoptedStyleSheets et attributs SVG).
 */

// ── Fonctions pures partagées : sources de la carte, Markdown sûr, fusion du flux ──
const RACINES_SOURCE_CARTE = new Set(["hub", "archives", "atelier", "banc", "code"]);
const EXTENSIONS_SOURCE_CARTE = new Set([".md", ".txt", ".json", ".jsonl", ".toml", ".py"]);
const DELAI_FLUX_MS = 300;
const DELAI_FLUX_CACHE_MS = 2000;
const DELAI_REPRISE_BASE_MS = 600;
const DELAI_REPRISE_MAX_MS = 5000;

const LIBELLE_ETAT_COMMANDE = {
  spec_en_cours: "spec en cours",
  plan_en_cours: "plan en cours",
  spec_proposee: "spec à valider",
  en_attente: "en attente",
  en_fabrication: "en fabrication",
  annulation_demandee: "annulation demandée",
  verification: "en vérification",
  livree: "livrée",
  integration: "en intégration",
  push_en_attente: "envoi en attente",
  conflit: "conflit",
  analyse_en_cours: "analyse en cours",
  etude_plan_en_cours: "plan d'étude en cours",
  etude_plan_propose: "plan d'étude à valider",
  etude_fabrication: "variantes en fabrication",
  etude_execution: "étude en exécution",
  rapport_en_cours: "rapport en cours",
  rapport_pret: "rapport prêt",
  interrompue: "interrompue",
  echec: "en échec",
  acceptee: "acceptée",
  abandonnee: "abandonnée",
};

const LIBELLE_ETAT_IDEE = {
  nouvelle: "nouvelle",
  retenue: "retenue",
  classee: "classée",
};

function libelleEtatCommande(etat, { classee = false } = {}) {
  const brut = String(etat || "").trim();
  if (!brut) return "";
  if (brut === "rapport_pret" && classee) return "rapport classé";
  return LIBELLE_ETAT_COMMANDE[brut] || brut.replace(/_/g, " ");
}

function libelleEtatIdee(etat) {
  const brut = String(etat || "").trim();
  if (!brut) return "";
  return LIBELLE_ETAT_IDEE[brut] || brut.replace(/_/g, " ");
}

function estCheminSourceCarte(brut) {
  if (typeof brut !== "string") return null;
  const texte = brut.trim();
  if (!texte || texte.length > 512) return null;
  const m = /^([a-z]+)\/([^\s:#?\\]+?)(?::(\d+(?:-\d+)?))?$/.exec(texte);
  if (!m) return null;
  const racine = m[1];
  const reste = m[2];
  const lignes = m[3] || "";
  if (!RACINES_SOURCE_CARTE.has(racine)) return null;
  if (lignes) {
    const bornes = lignes.split("-").map((x) => Number(x));
    if (bornes[0] < 1 || (bornes.length === 2 && bornes[1] < bornes[0])) return null;
  }
  if (reste.startsWith("/") || reste.endsWith("/") || reste.includes("//")) return null;
  const segments = reste.split("/");
  if (racine === "code" && segments.length < 2) return null;
  for (const seg of segments) {
    if (!seg || seg === "." || seg === "..") return null;
    if (seg.startsWith(".")) return null;
    const bas = seg.toLowerCase();
    if (bas === "jeton" || bas.startsWith("jeton.")) return null;
    if (bas.endsWith(".pem") || bas.endsWith(".key")) return null;
    if (bas.startsWith(".env") || bas === ".git") return null;
  }
  const dernier = segments[segments.length - 1];
  const idxPoint = dernier.lastIndexOf(".");
  if (idxPoint <= 0) return null;
  const ext = dernier.slice(idxPoint).toLowerCase();
  if (!EXTENSIONS_SOURCE_CARTE.has(ext)) return null;
  return { chemin: `${racine}/${reste}`, lignes };
}

function remplirCodeAvecCoupures(codeEl, texte, doc) {
  if (!texte.includes("/")) {
    codeEl.textContent = texte;
    return;
  }
  const morceaux = texte.split("/");
  for (let idx = 0; idx < morceaux.length; idx += 1) {
    const estDernier = idx === morceaux.length - 1;
    const bout = estDernier ? morceaux[idx] : `${morceaux[idx]}/`;
    if (bout) codeEl.appendChild(doc.createTextNode(bout));
    if (!estDernier) codeEl.appendChild(doc.createElement("wbr"));
  }
}

function rendreInlinesMarkdown(texte, { onSource = null, doc = document, dansGras = false } = {}) {
  const frag = doc.createDocumentFragment();
  if (!texte) return frag;
  let tampon = "";
  let i = 0;

  function viderTampon() {
    if (tampon) {
      frag.appendChild(doc.createTextNode(tampon));
      tampon = "";
    }
  }

  while (i < texte.length) {
    if (texte[i] === "`") {
      const fin = texte.indexOf("`", i + 1);
      if (fin > i + 1) {
        viderTampon();
        const contenu = texte.slice(i + 1, fin);
        const src = estCheminSourceCarte(contenu);
        if (src && typeof onSource === "function") {
          const btn = doc.createElement("button");
          btn.setAttribute("type", "button");
          btn.className = "source-bouton";
          btn.setAttribute("data-source-chemin", src.chemin);
          if (src.lignes) btn.setAttribute("data-source-lignes", src.lignes);
          const codeEl = doc.createElement("code");
          remplirCodeAvecCoupures(codeEl, contenu, doc);
          btn.appendChild(codeEl);
          btn.addEventListener("click", () => onSource(src.chemin, src.lignes));
          frag.appendChild(btn);
        } else {
          const codeEl = doc.createElement("code");
          const estCheminCode = contenu.includes("/") && !/\s/.test(contenu);
          codeEl.className = estCheminCode ? "md-code-ligne md-code-chemin" : "md-code-ligne";
          if (estCheminCode) {
            remplirCodeAvecCoupures(codeEl, contenu, doc);
          } else {
            codeEl.textContent = contenu;
          }
          frag.appendChild(codeEl);
        }
        i = fin + 1;
        continue;
      }
    }
    if (!dansGras && texte[i] === "*" && texte[i + 1] === "*") {
      const fin = texte.indexOf("**", i + 2);
      if (fin > i + 2) {
        viderTampon();
        const fort = doc.createElement("strong");
        fort.appendChild(
          rendreInlinesMarkdown(texte.slice(i + 2, fin), { onSource, doc, dansGras: true })
        );
        frag.appendChild(fort);
        i = fin + 2;
        continue;
      }
    }
    tampon += texte[i];
    i += 1;
  }
  viderTampon();
  return frag;
}

function decouperLigneTableau(ligne) {
  let propre = ligne.trim();
  if (propre.startsWith("|")) propre = propre.slice(1);
  if (propre.endsWith("|")) propre = propre.slice(0, -1);
  return propre.split("|").map((c) => c.trim());
}

function estSeparateurTableau(ligne) {
  return /^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(ligne);
}

function ouvrirClotureCode(ligne) {
  const m = /^[ ]{0,3}(`{3,}|~{3,})(.*)$/.exec(ligne);
  if (!m) return null;
  const marque = m[1];
  const info = m[2] || "";
  if (marque[0] === "`" && info.includes("`")) return null;
  return { car: marque[0], taille: marque.length };
}

function fermerClotureCode(ligne, cloture) {
  const m = /^[ ]{0,3}(`{3,}|~{3,})[ \t]*$/.exec(ligne);
  if (!m) return false;
  return m[1][0] === cloture.car && m[1].length >= cloture.taille;
}

function rendreMarkdown(texte, { onSource = null, doc = document } = {}) {
  const frag = doc.createDocumentFragment();
  if (typeof texte !== "string" || !texte) return frag;
  const lignes = texte.replace(/\r\n?/g, "\n").split("\n");
  let i = 0;

  function estDebutBlocSpecial(idx) {
    const l = lignes[idx];
    if (l === undefined || !l.trim()) return true;
    if (ouvrirClotureCode(l)) return true;
    if (/^#{1,6}\s+\S/.test(l)) return true;
    if (/^\s*[-*+]\s+/.test(l)) return true;
    if (/^\s*\d+\.\s+/.test(l)) return true;
    if (l.includes("|") && idx + 1 < lignes.length && estSeparateurTableau(lignes[idx + 1])) {
      return true;
    }
    return false;
  }

  while (i < lignes.length) {
    const ligne = lignes[i];
    if (!ligne.trim()) {
      i += 1;
      continue;
    }

    // 1. Bloc de code clôturé
    const cloture = ouvrirClotureCode(ligne);
    if (cloture) {
      i += 1;
      const codeLignes = [];
      while (i < lignes.length && !fermerClotureCode(lignes[i], cloture)) {
        codeLignes.push(lignes[i]);
        i += 1;
      }
      if (i < lignes.length) i += 1;
      const pre = doc.createElement("pre");
      pre.className = "md-code-bloc";
      const codeEl = doc.createElement("code");
      codeEl.textContent = codeLignes.join("\n");
      pre.appendChild(codeEl);
      frag.appendChild(pre);
      continue;
    }

    // 2. Titre (# à ######)
    const mTitre = /^(#{1,6})\s+(.+?)\s*#*$/.exec(ligne);
    if (mTitre) {
      const niveau = mTitre[1].length;
      const hEl = doc.createElement(`h${niveau}`);
      hEl.className = `md-titre md-titre-${niveau}`;
      hEl.appendChild(rendreInlinesMarkdown(mTitre[2], { onSource, doc }));
      frag.appendChild(hEl);
      i += 1;
      continue;
    }

    // 3. Tableau simple (ligne d'en-tête + ligne de séparation)
    if (ligne.includes("|") && i + 1 < lignes.length && estSeparateurTableau(lignes[i + 1])) {
      const entetes = decouperLigneTableau(ligne);
      i += 2;
      const corpsLignes = [];
      while (i < lignes.length && lignes[i].trim() && lignes[i].includes("|")) {
        corpsLignes.push(decouperLigneTableau(lignes[i]));
        i += 1;
      }
      const wrap = doc.createElement("div");
      wrap.className = "md-table-wrap";
      const table = doc.createElement("table");
      table.className = "md-table";
      const thead = doc.createElement("thead");
      const trH = doc.createElement("tr");
      entetes.forEach((cell) => {
        const th = doc.createElement("th");
        th.appendChild(rendreInlinesMarkdown(cell, { onSource, doc }));
        trH.appendChild(th);
      });
      thead.appendChild(trH);
      table.appendChild(thead);

      if (corpsLignes.length) {
        const tbody = doc.createElement("tbody");
        corpsLignes.forEach((row) => {
          const tr = doc.createElement("tr");
          for (let c = 0; c < entetes.length; c += 1) {
            const td = doc.createElement("td");
            td.appendChild(rendreInlinesMarkdown(row[c] || "", { onSource, doc }));
            tr.appendChild(td);
          }
          tbody.appendChild(tr);
        });
        table.appendChild(tbody);
      }
      wrap.appendChild(table);
      frag.appendChild(wrap);
      continue;
    }

    // 4. Liste à puces
    if (/^\s*[-*+]\s+/.test(ligne)) {
      const ul = doc.createElement("ul");
      ul.className = "md-liste";
      while (i < lignes.length && /^\s*[-*+]\s+/.test(lignes[i])) {
        const itemTxt = lignes[i].replace(/^\s*[-*+]\s+/, "");
        const li = doc.createElement("li");
        li.appendChild(rendreInlinesMarkdown(itemTxt, { onSource, doc }));
        ul.appendChild(li);
        i += 1;
      }
      frag.appendChild(ul);
      continue;
    }

    // 5. Liste numérotée
    if (/^\s*\d+\.\s+/.test(ligne)) {
      const ol = doc.createElement("ol");
      ol.className = "md-liste";
      while (i < lignes.length && /^\s*\d+\.\s+/.test(lignes[i])) {
        const itemTxt = lignes[i].replace(/^\s*\d+\.\s+/, "");
        const li = doc.createElement("li");
        li.appendChild(rendreInlinesMarkdown(itemTxt, { onSource, doc }));
        ol.appendChild(li);
        i += 1;
      }
      frag.appendChild(ol);
      continue;
    }

    // 6. Paragraphe
    const paraLignes = [];
    while (i < lignes.length && !estDebutBlocSpecial(i)) {
      paraLignes.push(lignes[i].trim());
      i += 1;
    }
    if (!paraLignes.length) {
      paraLignes.push(ligne.trim());
      i += 1;
    }
    const p = doc.createElement("p");
    p.className = "md-p";
    p.appendChild(rendreInlinesMarkdown(paraLignes.join(" "), { onSource, doc }));
    frag.appendChild(p);
  }
  return frag;
}

function extraireBlocsComplets(texte) {
  if (typeof texte !== "string" || !texte) {
    return { blocs: [], reste: "" };
  }
  const norm = texte.replace(/\r\n?/g, "\n");
  const parties = norm.split(/\n{2,}/);
  if (parties.length <= 1) {
    return { blocs: [], reste: norm };
  }
  const reste = parties.pop() || "";
  const blocs = parties.filter((b) => b.trim().length > 0);
  return { blocs, reste };
}

function creerEtatFlux(curseurInitial = 0) {
  return {
    curseur: typeof curseurInitial === "number" && curseurInitial >= 0 ? curseurInitial : 0,
    accuse: "Message reçu, l'assistant démarre…",
    lecturesCount: 0,
    derniereLecture: "",
    texteFlux: "",
    texteFinal: null,
    propositions: [],
    fini: false,
    etat: "en_cours",
    erreur: "",
  };
}

function fusionnerEvenementsFlux(etat, evenements, curseurServeur = null, finiServeur = false) {
  const suivant = {
    ...etat,
    propositions: Array.isArray(etat.propositions) ? [...etat.propositions] : [],
  };
  const liste = Array.isArray(evenements) ? evenements : [];
  for (const ev of liste) {
    if (!ev || typeof ev !== "object") continue;
    const n = typeof ev.n === "number" ? ev.n : null;
    if (n !== null && n <= suivant.curseur) continue;
    if (n !== null) suivant.curseur = n;
    const type = String(ev.type || "");
    const contenu = ev.contenu;
    if (type === "accuse") {
      suivant.accuse = typeof contenu === "string" && contenu.trim() ? contenu.trim() : suivant.accuse;
    } else if (type === "lecture") {
      suivant.lecturesCount += 1;
      suivant.derniereLecture = typeof contenu === "string" ? contenu.trim() : "";
    } else if (type === "texte") {
      if (typeof contenu === "string" && contenu.length > 0) {
        suivant.texteFlux += contenu;
      }
    } else if (type === "propositions") {
      if (Array.isArray(contenu)) {
        suivant.propositions = contenu;
      }
    } else if (type === "fin") {
      suivant.fini = true;
      suivant.etat = "fini";
      if (typeof contenu === "string" && contenu.length > 0) {
        suivant.texteFinal = contenu;
      }
    } else if (type === "erreur") {
      suivant.fini = true;
      suivant.etat = "erreur";
      suivant.erreur =
        typeof contenu === "string" && contenu.trim()
          ? contenu.trim()
          : "L'assistant a rencontré une erreur.";
    } else if (type === "arret") {
      suivant.fini = true;
      suivant.etat = "arrete";
    }
  }
  if (typeof curseurServeur === "number" && curseurServeur > suivant.curseur) {
    suivant.curseur = curseurServeur;
  }
  if (finiServeur) {
    suivant.fini = true;
    if (suivant.etat === "en_cours") suivant.etat = "fini";
  }
  return suivant;
}

function calculerDelaiReprise(nbErreurs, pageCachee = false) {
  if (nbErreurs > 0) {
    const exp = DELAI_REPRISE_BASE_MS * Math.pow(2, Math.min(nbErreurs - 1, 6));
    const borne = Math.min(DELAI_REPRISE_MAX_MS, exp);
    return pageCachee ? Math.max(borne, DELAI_FLUX_CACHE_MS) : borne;
  }
  return pageCachee ? DELAI_FLUX_CACHE_MS : DELAI_FLUX_MS;
}

// ── Mesures d'utilité : textes (une valeur inconnue n'est jamais montrée comme un zéro) ──
const MIN_COMMANDES_POUR_TAUX = 5;
const NATURES_MESUREES = [
  { cle: "modification", titre: "Commandes", une: "commande livrée", des: "commandes livrées" },
  { cle: "analyse", titre: "Analyses croisées", une: "analyse rendue", des: "analyses rendues" },
  { cle: "etude", titre: "Études", une: "étude rendue", des: "études rendues" },
];

function estNombre(v) {
  return typeof v === "number" && Number.isFinite(v) && v >= 0;
}

function dureeLisible(secondes) {
  if (!estNombre(secondes)) return "inconnu";
  const total = Math.round(secondes);
  const heures = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (heures >= 48) return `${Math.round(heures / 24)} jours`;
  if (heures) return `${heures} h ${String(minutes).padStart(2, "0")}`;
  return minutes ? `${minutes} min ${String(s).padStart(2, "0")} s` : `${s} s`;
}

function jetonsLisibles(n) {
  if (!estNombre(n)) return "inconnu";
  if (n < 1000) return String(n);
  if (n < 999500) return `${Math.round(n / 1000)} k`;
  return `${(n / 1e6).toFixed(1).replace(".", ",")} M`;
}

/** « 1 sur 1 » tant que l'échantillon est trop petit, un pourcentage ensuite. */
function tauxLisible(taux, total) {
  if (!estNombre(taux) || !total) return "inconnu";
  if (total < MIN_COMMANDES_POUR_TAUX) return `${Math.round(taux * total)} sur ${total}`;
  return `${Math.round(taux * 100)} %`;
}

function phraseMesures(mesures) {
  const par = (mesures && mesures.par_nature) || {};
  const morceaux = NATURES_MESUREES.filter((n) => par[n.cle] && par[n.cle].terminees > 0).map((n) => {
    const b = par[n.cle];
    const delai = estNombre(b.duree_mediane_s)
      ? ` en ${dureeLisible(b.duree_mediane_s)}` +
        (b.terminees > 1 ? " (médiane)" : "") +
        (estNombre(b.massi_mediane_s) && b.massi_mediane_s >= 1 ? `, dont ${dureeLisible(b.massi_mediane_s)} à attendre ton geste` : "")
      : "";
    return `${b.terminees} ${b.terminees > 1 ? n.des : n.une}${delai}.`;
  });
  if (morceaux.length) return morceaux.join(" ");
  const passees = NATURES_MESUREES.some((n) => par[n.cle] && par[n.cle].total > 0);
  return passees
    ? "Aucune commande terminée pour l'instant : pas encore de durée à montrer."
    : "Aucune commande pour l'instant : rien à mesurer.";
}

function libelleSemaine(cle) {
  const m = /^\d{4}-W(\d{2})$/.exec(String(cle || ""));
  return m ? `S${Number(m[1])}` : String(cle || "");
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    dureeLisible,
    jetonsLisibles,
    tauxLisible,
    phraseMesures,
    estCheminSourceCarte,
    rendreMarkdown,
    extraireBlocsComplets,
    creerEtatFlux,
    fusionnerEvenementsFlux,
    calculerDelaiReprise,
    libelleEtatCommande,
    libelleEtatIdee,
  };
}

(function () {
  if (typeof document === "undefined" || typeof window === "undefined") return;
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
        const err = new Error(code + msg);
        err.code = data.code || "";
        err.status = resp.status;
        err.details = data.details || null;
        throw err;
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
    const etatLisible = libelleEtatCommande(cmd.etat, { classee: Boolean(cmd.classee) }) || "—";
    const entete = [
      `Commande : ${cmd.titre || cmd.id || ""}`,
      `Dépôt : ${cmd.depot || "—"} · Voie : ${cmd.voie || "normale"} · État : ${etatLisible}`,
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
    const etatLisible = libelleEtatCommande(cmd.etat, { classee: Boolean(cmd.classee) }) || "—";
    const lignes = [
      `Commande : ${cmd.titre || cmd.id || ""}`,
      `Dépôt : ${cmd.depot || "—"} · Voie : ${cmd.voie || "normale"} · État : ${etatLisible}`,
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
    if (geste.action === "voir_plan_etude" || geste.action === "valider_plan_etude") {
      const mId = /\/api\/commandes\/([^/]+)/.exec(geste.url || "");
      const cmdId = mId ? mId[1] : "";
      if (cmdId) {
        ouvrirVuePlanEtude(cmdId, geste.titre_commande || cmdId);
      }
      return;
    }
    if (geste.action === "lire_rapport") {
      const mId = /\/api\/commandes\/([^/]+)/.exec(geste.url || "");
      const cmdId = mId ? mId[1] : "";
      if (cmdId) {
        ouvrirVueRapportCommande(cmdId, geste.titre_commande || cmdId);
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
    if (
      geste.action === "corriger_spec" ||
      geste.action === "renvoyer" ||
      geste.action === "corriger_plan_etude"
    ) {
      let titrePanneau = `Renvoyer · ${geste.titre_commande || ""}`;
      if (geste.action === "corriger_spec") {
        titrePanneau = `Corriger la spec · ${geste.titre_commande || ""}`;
      } else if (geste.action === "corriger_plan_etude") {
        titrePanneau = `Corriger le plan · ${geste.titre_commande || ""}`;
      }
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
      } else if (geste.action === "classer") {
        await apiRequete(geste.url, { method: "POST", body: geste.payload || {} });
        avis("Rapport classé.");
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
    let libelleBtn = "Renvoyer la commande";
    if (geste.action === "corriger_spec") libelleBtn = "Envoyer la correction";
    else if (geste.action === "corriger_plan_etude") libelleBtn = "Corriger le plan";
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
            let msgOk = "Commande renvoyée.";
            if (geste.action === "corriger_spec") msgOk = "Correction de spec demandée.";
            else if (geste.action === "corriger_plan_etude") msgOk = "Correction du plan demandée.";
            avis(msgOk);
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
          construireFormulaireIdee(),
          h("button", { type: "button", class: "geste", "data-focus-cle": "lentille:atelier:outil:mesures", onclick: ouvrirVueMesures }, "Mesures")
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
    const verbes = [
      [
        "Demander à l'assistant",
        "Assistant · A",
        () => ouvrirPanneauAssistant(declencheur || document.activeElement),
      ],
    ];
    if (d && d.atelier_disponible) {
      verbes.push([
        "Passer une commande",
        "Atelier",
        () => ouvrirPanneauPalette("Passer une commande", construireFormulaireCommande({ onSucces: fermerPalette })),
      ]);
      verbes.push(["Mesures de l'Atelier", "Atelier", ouvrirVueMesures]);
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
    if (!p.open) declencheur = document.activeElement;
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

  // ── Vues partagées : sources de la carte, plan d'étude et rapports ──────────
  function construireBlocSourceLignes(contenu, ligneDebut, ligneFin) {
    const texte = typeof contenu === "string" ? contenu : "";
    if (!texte) return { noeud: h("pre", { class: "texte-brut" }, "(fichier vide)"), cible: null };
    const lignes = texte.replace(/\r\n?/g, "\n").split("\n");
    const bloc = h("div", { class: "source-code" });
    let premiereCible = null;
    for (let i = 0; i < lignes.length; i += 1) {
      const num = i + 1;
      const estCible =
        typeof ligneDebut === "number" &&
        typeof ligneFin === "number" &&
        num >= ligneDebut &&
        num <= ligneFin;
      const ligneEl = h(
        "div",
        {
          class: "source-ligne" + (estCible ? " source-ligne-cible" : ""),
          "data-ligne": String(num),
        },
        h("span", { class: "source-num" }, String(num)),
        h("span", { class: "source-texte" }, lignes[i] || " ")
      );
      if (estCible && !premiereCible) premiereCible = ligneEl;
      bloc.append(ligneEl);
    }
    return { noeud: bloc, cible: premiereCible };
  }

  async function ouvrirSource(chemin, lignes = "") {
    if (!chemin) return;
    const corps = h("div", { class: "vue-document", "hx-disable": true });
    corps.append(h("p", { class: "detail" }, "Chargement de la source…"));
    ouvrirPanneauPalette(`Source · ${chemin}${lignes ? ":" + lignes : ""}`, corps);
    try {
      const cheminRequete = lignes ? `${chemin}:${lignes}` : chemin;
      const res = await apiRequete(`/api/assistant/source?chemin=${encodeURIComponent(cheminRequete)}`);
      let ligneDebut = typeof res.ligne_debut === "number" ? res.ligne_debut : null;
      let ligneFin = typeof res.ligne_fin === "number" ? res.ligne_fin : ligneDebut;
      if (ligneDebut === null && lignes) {
        const bornes = String(lignes).split("-").map((x) => Number(x));
        if (Number.isInteger(bornes[0]) && bornes[0] >= 1) {
          ligneDebut = bornes[0];
          ligneFin = bornes.length === 2 && Number.isInteger(bornes[1]) ? bornes[1] : bornes[0];
        }
      }
      const meta = [];
      if (res.racine) meta.push(res.racine);
      if (typeof res.taille === "number") {
        meta.push(res.taille >= 1024 ? `${(res.taille / 1024).toFixed(1)} Ko` : `${res.taille} o`);
      }
      if (ligneDebut !== null) {
        meta.push(ligneFin && ligneFin !== ligneDebut ? `lignes ${ligneDebut}-${ligneFin}` : `ligne ${ligneDebut}`);
      }
      const { noeud, cible } = construireBlocSourceLignes(res.contenu || "", ligneDebut, ligneFin);
      corps.replaceChildren(h("p", { class: "vue-document-meta" }, meta.join(" · ")), noeud);
      if (cible && typeof cible.scrollIntoView === "function") {
        cible.scrollIntoView({ block: "center" });
      }
    } catch (err) {
      corps.replaceChildren(h("p", { class: "msg-erreur-inline", role: "alert" }, err.message));
    }
  }

  function formaterPlanEtudeSecours(cmd) {
    if (cmd && typeof cmd.plan_etude_markdown === "string" && cmd.plan_etude_markdown.trim()) {
      return cmd.plan_etude_markdown;
    }
    if (cmd && cmd.plan_etude && typeof cmd.plan_etude === "object") {
      return "```json\n" + JSON.stringify(cmd.plan_etude, null, 2) + "\n```";
    }
    return "(plan d'étude indisponible pour l'instant)";
  }

  async function ouvrirVuePlanEtude(commandeId, titreInitial = "") {
    const conteneur = h("div", { class: "vue-document vue-plan-etude", "hx-disable": true });
    const zoneStatut = h("p", { class: "vue-document-statut", role: "status", hidden: true });
    const zoneMeta = h("p", { class: "vue-document-meta" }, "Chargement du plan d'étude…");
    const zoneContenu = h("div", { class: "md-contenu" });
    const zonePlan = h("div", { class: "vue-plan-corps", tabindex: "0" }, zoneContenu);
    const zoneIndiceLecture = h(
      "p",
      { class: "vue-document-indice", hidden: true },
      "Fais défiler le plan jusqu'à la fin pour activer la validation."
    );
    const btnValider = h(
      "button",
      { type: "button", class: "geste geste-accent", disabled: true },
      "Valider le plan d'étude"
    );
    const btnCorriger = h("button", { type: "button", class: "geste", disabled: true }, "Corriger");
    const barreActions = h("div", { class: "vue-document-actions" }, btnValider, btnCorriger);
    const zoneCorrection = h("div", { class: "vue-document-correction", hidden: true });

    conteneur.append(zoneMeta, zoneStatut, zonePlan, zoneIndiceLecture, barreActions, zoneCorrection);
    ouvrirPanneauPalette(`Plan d'étude · ${titreInitial || commandeId}`, conteneur);

    let revisionAffichee = null;
    let commandeAffichee = null;
    let planLuEnEntier = false;

    function afficherStatut(texte, estErreur = false) {
      zoneStatut.textContent = texte;
      zoneStatut.className = estErreur ? "msg-erreur-inline" : "vue-document-statut";
      zoneStatut.hidden = !texte;
    }

    function verifierLecturePlan() {
      const toutVisible = zonePlan.scrollHeight <= zonePlan.clientHeight + 8;
      const auBout = zonePlan.scrollTop + zonePlan.clientHeight >= zonePlan.scrollHeight - 8;
      if (toutVisible || auBout) {
        planLuEnEntier = true;
      }
      const peutValider = Boolean(
        commandeAffichee &&
          commandeAffichee.etat === "etude_plan_propose" &&
          revisionAffichee !== null
      );
      btnValider.disabled = !(peutValider && planLuEnEntier);
      btnCorriger.disabled = !peutValider;
      zoneIndiceLecture.hidden = !(peutValider && !planLuEnEntier);
    }

    zonePlan.addEventListener("scroll", verifierLecturePlan);

    async function chargerPlan({ messageStatut = "" } = {}) {
      revisionAffichee = null;
      commandeAffichee = null;
      planLuEnEntier = false;
      zonePlan.scrollTop = 0;
      btnValider.disabled = true;
      btnCorriger.disabled = true;
      zoneIndiceLecture.hidden = true;
      zoneCorrection.hidden = true;
      zoneCorrection.replaceChildren();
      if (messageStatut) afficherStatut(messageStatut, true);
      else afficherStatut("");
      try {
        const res = await apiRequete(`/api/commandes/${encodeURIComponent(commandeId)}`);
        const cmd = res.commande || {};
        commandeAffichee = cmd;
        const rev = typeof cmd.revision === "number" ? cmd.revision : null;
        const planMd = formaterPlanEtudeSecours(cmd);
        const etatLisible = libelleEtatCommande(cmd.etat, { classee: Boolean(cmd.classee) });
        const info = [
          cmd.depot ? `Dépôt : ${cmd.depot}` : null,
          etatLisible ? `État : ${etatLisible}` : null,
          rev !== null ? `Révision ${rev}` : null,
        ]
          .filter(Boolean)
          .join(" · ");
        zoneMeta.textContent = info || commandeId;
        zoneContenu.replaceChildren(rendreMarkdown(planMd, { onSource: ouvrirSource }));
        revisionAffichee = rev;
        const peutValider = cmd.etat === "etude_plan_propose" && revisionAffichee !== null;
        verifierLecturePlan();
        if (typeof requestAnimationFrame === "function") {
          requestAnimationFrame(() => verifierLecturePlan());
        }
        if (!peutValider && !messageStatut) {
          afficherStatut("Ce plan d'étude n'est plus en attente de validation.", false);
        }
      } catch (err) {
        afficherStatut(err.message, true);
      }
    }

    btnValider.addEventListener("click", async () => {
      if (btnValider.disabled || revisionAffichee === null) return;
      const revEnvoyee = revisionAffichee;
      btnValider.disabled = true;
      btnCorriger.disabled = true;
      try {
        await apiRequete(`/api/commandes/${encodeURIComponent(commandeId)}/valider-plan-etude`, {
          method: "POST",
          body: {
            revision: revEnvoyee,
            cle_idempotence: `${commandeId}:${revEnvoyee}:valider_plan_etude`,
          },
        });
        avis("Plan d'étude validé.");
        fermerPalette();
        await rafraichirVue({ forcer: true });
        if (assistantConversationId) {
          chargerConversationAssistant(assistantConversationId, { silencieux: true });
        }
      } catch (err) {
        if (err.code === "REVISION_PERIMEE" || err.status === 409) {
          await chargerPlan({
            messageStatut:
              "Ce plan d'étude a changé entre-temps (révision périmée). Le plan à jour a été rechargé et rien n'a été validé.",
          });
          return;
        }
        afficherStatut(err.message, true);
        verifierLecturePlan();
      }
    });

    btnCorriger.addEventListener("click", () => {
      if (btnCorriger.disabled || revisionAffichee === null) return;
      if (!zoneCorrection.hidden) {
        zoneCorrection.hidden = true;
        return;
      }
      const champRem = h("textarea", {
        class: "champ",
        rows: 3,
        maxlength: 5000,
        placeholder: "Précise ce qu'il faut ajuster dans le plan d'étude…",
        required: true,
      });
      const btnEnvoyerCorr = h("button", { type: "submit", class: "geste" }, "Envoyer la correction");
      const formCorr = h(
        "form",
        {
          class: "form-compact",
          onsubmit: async (e) => {
            e.preventDefault();
            const remarque = champRem.value.trim();
            if (!remarque || revisionAffichee === null) return;
            const revEnvoyee = revisionAffichee;
            btnEnvoyerCorr.disabled = true;
            btnValider.disabled = true;
            btnCorriger.disabled = true;
            try {
              await apiRequete(`/api/commandes/${encodeURIComponent(commandeId)}/corriger-plan-etude`, {
                method: "POST",
                body: {
                  remarque,
                  revision: revEnvoyee,
                  cle_idempotence: `${commandeId}:${revEnvoyee}:corriger_plan_etude`,
                },
              });
              avis("Correction du plan demandée.");
              fermerPalette();
              await rafraichirVue({ forcer: true });
              if (assistantConversationId) {
                chargerConversationAssistant(assistantConversationId, { silencieux: true });
              }
            } catch (err) {
              if (err.code === "REVISION_PERIMEE" || err.status === 409) {
                await chargerPlan({
                  messageStatut:
                    "Révision périmée : le plan à jour a été rechargé avant toute correction.",
                });
                return;
              }
              afficherStatut(err.message, true);
              btnEnvoyerCorr.disabled = false;
              verifierLecturePlan();
            }
          },
        },
        h("label", {}, "Remarque sur le plan", champRem),
        btnEnvoyerCorr
      );
      zoneCorrection.replaceChildren(formCorr);
      zoneCorrection.hidden = false;
      champRem.focus();
    });

    await chargerPlan();
  }

  function carteMesures(nature, b) {
    const finies = b.terminees + b.echecs;
    const lignes = [
      ["Terminées", String(b.terminees)],
      ["En cours", String(b.en_cours)],
      b.abandonnees ? ["Abandonnées", String(b.abandonnees)] : null,
      finies ? ["En échec", tauxLisible(b.taux_echec, finies)] : null,
      nature.cle === "modification" && b.terminees
        ? ["Acceptées du premier coup", tauxLisible(b.taux_premier_passage, b.terminees)]
        : null,
      b.terminees ? ["Durée médiane", dureeLisible(b.duree_mediane_s)] : null,
      b.terminees ? ["dont attente de ton geste", dureeLisible(b.massi_mediane_s)] : null,
      ["Jetons des stagiaires", jetonsLisibles(Object.values(b.jetons_par_agent || {}).reduce((a, n) => a + n, 0) || null)],
    ].filter(Boolean);
    return h(
      "section",
      { class: "mesures-carte" },
      h("h4", {}, nature.titre),
      h("dl", {}, ...lignes.flatMap(([t, v]) => [h("dt", {}, t), h("dd", {}, v)])),
      finies < MIN_COMMANDES_POUR_TAUX
        ? h("p", { class: "mesures-reserve" }, "Trop peu de commandes pour conclure.")
        : null
    );
  }

  function graphiqueSemaines(semaines) {
    const L = 36;
    const H = 64;
    const max = Math.max(1, ...semaines.map((s) => s.terminees + s.echecs));
    const resume = semaines
      .map((s) => `${libelleSemaine(s.semaine)} : ${s.terminees} terminée(s), ${s.echecs} en échec`)
      .join(" ; ");
    const svg = svgEl("svg", {
      class: "mesures-semaines",
      viewBox: `0 0 ${L * semaines.length} ${H + 30}`,
      role: "img",
      "aria-label": resume,
    });
    semaines.forEach((s, i) => {
      const x = i * L + 8;
      const hOk = (s.terminees / max) * H;
      const hKo = (s.echecs / max) * H;
      svg.append(svgEl("line", { class: "axe", x1: x - 4, x2: x + 24, y1: H + 14, y2: H + 14 }));
      if (hOk) svg.append(svgEl("rect", { class: "ok", x, y: 14 + H - hOk, width: 20, height: hOk }));
      if (hKo) svg.append(svgEl("rect", { class: "ko", x: x + 0.75, y: 14 + H - hOk - hKo, width: 18.5, height: hKo }));
      const total = s.terminees + s.echecs;
      if (total) {
        const n = svgEl("text", { x: x + 10, y: 10 + H - hOk - hKo });
        n.textContent = s.echecs ? `${s.terminees}+${s.echecs}` : String(total);
        svg.append(n);
      }
      const nom = svgEl("text", { class: "nom", x: x + 10, y: H + 26 });
      nom.textContent = libelleSemaine(s.semaine);
      svg.append(nom);
    });
    return svg;
  }

  function barrePartage(c) {
    if (!estNombre(c.massi_s) || !estNombre(c.forge_s) || c.massi_s + c.forge_s === 0) return "inconnu";
    const part = (c.massi_s / (c.massi_s + c.forge_s)) * 100;
    const svg = svgEl("svg", {
      class: "mesures-partage",
      viewBox: "0 0 100 8",
      preserveAspectRatio: "none",
      "aria-hidden": "true",
    });
    svg.append(
      svgEl("rect", { class: "forge", x: 0, y: 0, width: 100, height: 8 }),
      svgEl("rect", { class: "massi", x: 0, y: 0, width: part, height: 8 })
    );
    return h("div", {}, svg, h("span", { class: "mesures-part" }, `toi ${dureeLisible(c.massi_s)}`), " ", h("span", { class: "mesures-part" }, `Forge ${dureeLisible(c.forge_s)}`));
  }

  function tableauRecentes(recentes) {
    const entetes = ["Commande", "État", "Durée", "Qui attendait qui", "Jetons"];
    return h(
      "div",
      { class: "mesures-tableau", tabindex: "0", role: "region", "aria-label": "Commandes récentes" },
      h(
        "table",
        {},
        h("thead", {}, h("tr", {}, ...entetes.map((t) => h("th", { scope: "col" }, t)))),
        h(
          "tbody",
          {},
          ...recentes.map((c) =>
            h(
              "tr",
              {},
              h("td", {}, c.titre || c.id, h("span", { class: "mesures-depot" }, c.depot || "")),
              h("td", {}, libelleEtatCommande(c.etat)),
              h("td", {}, dureeLisible(c.duree_totale_s)),
              h("td", {}, barrePartage(c)),
              h("td", {}, jetonsLisibles(c.jetons))
            )
          )
        )
      )
    );
  }

  async function ouvrirVueMesures() {
    // La phrase de tête remplace le texte d'attente dans la même zone, pour qu'un lecteur d'écran l'annonce.
    const phrase = h("p", { class: "mesures-phrase", role: "status" }, "Calcul des mesures…");
    const zone = h(
      "div",
      { class: "vue-document vue-mesures", "hx-disable": true, tabindex: "0", role: "region", "aria-label": "Mesures de l'Atelier" },
      phrase
    );
    ouvrirPanneauPalette("Mesures de l'Atelier", zone);
    try {
      const m = (await apiRequete("/api/atelier/mesures")).mesures;
      if (!m || !m.par_nature || !Array.isArray(m.semaines) || !Array.isArray(m.recentes)) {
        throw new Error("Réponse illisible du Trône. Ferme ce panneau et réessaie.");
      }
      const cartes = NATURES_MESUREES.filter((n) => m.par_nature[n.cle] && m.par_nature[n.cle].total > 0);
      const contenu = [];
      if (cartes.length) {
        contenu.push(
          h("div", { class: "mesures-cartes" }, ...cartes.map((n) => carteMesures(n, m.par_nature[n.cle]))),
          h("h4", {}, "Commandes finies par semaine"),
          graphiqueSemaines(m.semaines),
          h("p", { class: "vue-document-indice" }, "Barre pleine : terminées. Contour pointillé : en échec."),
          h("h4", {}, "Commandes récentes"),
          tableauRecentes(m.recentes),
          h(
            "p",
            { class: "vue-document-indice" },
            "« Toi » : la commande attendait un geste de ta part, nuit comprise. Ce n'est pas ton temps de travail."
          )
        );
      }
      if (m.illisibles) {
        contenu.push(h("p", { class: "msg-erreur-inline" }, `${m.illisibles} commande(s) illisible(s), non comptée(s).`));
      }
      phrase.textContent = phraseMesures(m);
      zone.append(...contenu);
    } catch (err) {
      zone.replaceChildren(h("p", { class: "msg-erreur-inline", role: "alert" }, err.message));
    }
  }

  async function ouvrirVueRapportCommande(commandeId, titreInitial = "") {
    const conteneur = h("div", { class: "vue-document", "hx-disable": true });
    const zoneStatut = h("p", { class: "vue-document-statut", role: "status", hidden: true });
    const zoneMeta = h("p", { class: "vue-document-meta" }, "Chargement du rapport…");
    const zoneContenu = h("div", { class: "md-contenu" });
    const btnClasser = h("button", { type: "button", class: "geste", hidden: true }, "Classer");
    const btnResumer = h(
      "button",
      {
        type: "button",
        class: "geste geste-accent",
        "data-action": "resumer-rapport",
        hidden: true,
      },
      "Résumer le rapport"
    );
    const barreActions = h("div", { class: "vue-document-actions" }, btnResumer, btnClasser);

    conteneur.append(zoneMeta, zoneStatut, zoneContenu, barreActions);
    ouvrirPanneauPalette(`Rapport · ${titreInitial || commandeId}`, conteneur);

    let revisionCourante = null;
    let titreEffectif = titreInitial || commandeId;

    try {
      const [resRap, resCmd] = await Promise.all([
        apiRequete(`/api/commandes/${encodeURIComponent(commandeId)}/rapport`),
        apiRequete(`/api/commandes/${encodeURIComponent(commandeId)}`).catch(() => null),
      ]);
      const cmd = (resCmd && resCmd.commande) || {};
      if (cmd.titre) titreEffectif = cmd.titre;
      revisionCourante = typeof cmd.revision === "number" ? cmd.revision : null;
      const metaParts = [
        cmd.nature === "etude" ? "Étude" : cmd.nature === "analyse" ? "Analyse croisée" : null,
        cmd.depot ? `Dépôt : ${cmd.depot}` : null,
        cmd.classee ? "Classé" : "Rapport prêt",
      ].filter(Boolean);
      zoneMeta.textContent = metaParts.join(" · ") || commandeId;
      zoneContenu.replaceChildren(
        rendreMarkdown(resRap.markdown || "(rapport vide)", { onSource: ouvrirSource })
      );

      if (assistantDisponible) {
        btnResumer.hidden = false;
        btnResumer.disabled = tourAssistantOccupe();
      }
      if (!cmd.classee) {
        btnClasser.hidden = false;
      }
    } catch (err) {
      zoneStatut.textContent = err.message;
      zoneStatut.className = "msg-erreur-inline";
      zoneStatut.hidden = false;
    }

    btnClasser.addEventListener("click", async () => {
      if (btnClasser.disabled) return;
      btnClasser.disabled = true;
      try {
        const body = revisionCourante !== null ? { revision: revisionCourante } : {};
        await apiRequete(`/api/commandes/${encodeURIComponent(commandeId)}/classer`, {
          method: "POST",
          body,
        });
        avis("Rapport classé.");
        btnClasser.hidden = true;
        zoneMeta.textContent = `${zoneMeta.textContent.replace("Rapport prêt", "Classé")}`;
        await rafraichirVue({ forcer: true });
        if (assistantConversationId) {
          chargerConversationAssistant(assistantConversationId, { silencieux: true });
        }
      } catch (err) {
        zoneStatut.textContent = err.message;
        zoneStatut.className = "msg-erreur-inline";
        zoneStatut.hidden = false;
        btnClasser.disabled = false;
      }
    });

    btnResumer.addEventListener("click", () => {
      fermerPalette();
      demarrerResumeRapport(commandeId, titreEffectif);
    });
  }

  // ── Panneau de l'assistant de la Forge ───────────────────────────────────────
  const CLE_SESSION_ASSISTANT = "trone.assistant.session";
  const RE_IDENT_ASSISTANT = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/;

  const cadreEl = $(".cadre");
  const panneauAssistantEl = $("#panneau-assistant");
  const btnOuvrirAssistantCentre = $("#ouvrir-assistant-centre");
  const btnFermerAssistant = $("#assistant-fermer");
  const btnHistoriqueAssistant = $("#assistant-btn-historique");
  const btnNouveauAssistant = $("#assistant-btn-nouveau");
  const zoneHistoriqueAssistant = $("#assistant-historique");
  const listeConversationsEl = $("#assistant-liste-conversations");
  const zoneIndisponibleAssistant = $("#assistant-indisponible");
  const filAssistantEl = $("#assistant-fil");
  const videAssistantEl = $("#assistant-vide");
  const messagesAssistantEl = $("#assistant-messages");
  const commandesLieesEl = $("#assistant-commandes-liees");
  const formAssistantEl = $("#assistant-formulaire");
  const saisieAssistantEl = $("#assistant-saisie");
  const btnEnvoyerAssistant = $("#assistant-envoyer");
  const barreTourEl = $("#assistant-tour-barre");
  const statutTourEl = $("#assistant-tour-statut");
  const btnArreterTour = $("#assistant-arreter");

  let assistantOuvert = false;
  let assistantDisponible =
    !panneauAssistantEl || panneauAssistantEl.dataset.assistantDisponible !== "false";
  let declencheurAssistant = null;
  let assistantConversationId = null;
  let assistantConversationData = null;
  let lecteurFluxActif = null;
  let envoiAssistantEnCours = false;
  // Change à chaque changement de conversation : le retour d'un envoi antérieur est alors ignoré à l'écran.
  let generationConversation = 0;
  let compteurLecteurFlux = 0;

  function tourAssistantOccupe() {
    return envoiAssistantEnCours || Boolean(lecteurFluxActif);
  }

  function estPanneauAssistantPleinEcran() {
    return window.innerWidth <= 800;
  }

  function majModePanneauAssistant() {
    if (!panneauAssistantEl) return;
    const modal = assistantOuvert && estPanneauAssistantPleinEcran();
    if (modal) {
      panneauAssistantEl.setAttribute("role", "dialog");
      panneauAssistantEl.setAttribute("aria-modal", "true");
      if (cadreEl) {
        cadreEl.inert = true;
        cadreEl.setAttribute("inert", "");
      }
    } else {
      panneauAssistantEl.setAttribute("role", "complementary");
      panneauAssistantEl.removeAttribute("aria-modal");
      if (cadreEl) {
        cadreEl.inert = false;
        cadreEl.removeAttribute("inert");
      }
    }
  }

  function estVisibleDansConteneur(el, racine) {
    let cur = el;
    while (cur && cur !== racine) {
      if (cur.hidden) return false;
      cur = cur.parentNode;
    }
    return true;
  }

  function elementsFocusablesPanneau() {
    if (!panneauAssistantEl) return [];
    const candidats = panneauAssistantEl.querySelectorAll(
      'button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'
    );
    return [...candidats].filter((el) => !el.disabled && estVisibleDansConteneur(el, panneauAssistantEl));
  }

  function lireSessionAssistant() {
    try {
      const brut = window.sessionStorage.getItem(CLE_SESSION_ASSISTANT);
      if (!brut) return null;
      const obj = JSON.parse(brut);
      if (!obj || typeof obj !== "object") return null;
      const cid =
        typeof obj.conversation_id === "string" && RE_IDENT_ASSISTANT.test(obj.conversation_id)
          ? obj.conversation_id
          : null;
      const tid =
        typeof obj.tour_id === "string" && RE_IDENT_ASSISTANT.test(obj.tour_id)
          ? obj.tour_id
          : null;
      if (!cid) return null;
      return { conversation_id: cid, tour_id: tid };
    } catch (_err) {
      return null;
    }
  }

  function ecrireSessionAssistant({ conversation_id = null, tour_id = null } = {}) {
    try {
      if (!conversation_id || !RE_IDENT_ASSISTANT.test(conversation_id)) {
        window.sessionStorage.removeItem(CLE_SESSION_ASSISTANT);
        return;
      }
      const payload = {
        conversation_id,
        tour_id: tour_id && RE_IDENT_ASSISTANT.test(tour_id) ? tour_id : null,
      };
      window.sessionStorage.setItem(CLE_SESSION_ASSISTANT, JSON.stringify(payload));
    } catch (_err) {
      // sessionStorage indisponible
    }
  }

  function majControlesEnvoiAssistant() {
    const bloque = !assistantDisponible || tourAssistantOccupe();
    if (btnEnvoyerAssistant) {
      btnEnvoyerAssistant.disabled = bloque;
    }
    document.querySelectorAll(".assistant-exemple").forEach((btn) => {
      btn.disabled = bloque;
    });
    document.querySelectorAll('button[data-action="resumer-rapport"]').forEach((btn) => {
      btn.disabled = bloque;
    });
  }

  function majDisponibiliteAssistant(disponible) {
    assistantDisponible = Boolean(disponible);
    if (panneauAssistantEl) {
      panneauAssistantEl.dataset.assistantDisponible = String(assistantDisponible);
    }
    if (zoneIndisponibleAssistant) {
      zoneIndisponibleAssistant.hidden = assistantDisponible;
    }
    if (saisieAssistantEl) {
      saisieAssistantEl.disabled = !assistantDisponible;
    }
    majControlesEnvoiAssistant();
  }

  function majBarreTourActif(actif, messageStatut = "L'assistant réfléchit…") {
    if (barreTourEl) barreTourEl.hidden = !actif;
    if (statutTourEl && messageStatut) statutTourEl.textContent = messageStatut;
    majControlesEnvoiAssistant();
  }

  function defilerBasAssistant() {
    if (!filAssistantEl) return;
    filAssistantEl.scrollTop = filAssistantEl.scrollHeight;
  }

  function libelleTypeProposition(type) {
    return (
      {
        idee: "Idée",
        commande: "Commande",
        analyse: "Analyse croisée",
        etude: "Étude",
      }[type] || String(type || "Proposition")
    );
  }

  function libelleBoutonProposition(type) {
    return (
      {
        idee: "Garder l'idée",
        commande: "Passer la commande",
        analyse: "Lancer l'analyse",
        etude: "Préparer l'étude",
      }[type] || "Exécuter"
    );
  }

  function ouvrirCommandeDansAtelier(commandeId) {
    const stDiv = trouverParDataset($("#stations"), ".station", "id", "atelier");
    if (stDiv) {
      // En plein écran, l'Atelier s'ouvrirait derrière le panneau, sur un fond inerte.
      if (estPanneauAssistantPleinEcran()) fermerPanneauAssistant(false);
      ouvrirLentille("atelier", stDiv.querySelector("button"));
    } else if (commandeId) {
      avis(`Commande ${commandeId} dans l'Atelier.`);
    }
  }

  function trouverCommandeCourante(commandeId) {
    if (!commandeId) return null;
    const cmdsConv =
      assistantConversationData && Array.isArray(assistantConversationData.commandes)
        ? assistantConversationData.commandes
        : [];
    const depuisConv = cmdsConv.find((c) => c && c.id === commandeId);
    if (depuisConv) return depuisConv;
    const itemsAtelier =
      vueCourante &&
      vueCourante.stations &&
      vueCourante.stations.atelier &&
      Array.isArray(vueCourante.stations.atelier.items)
        ? vueCourante.stations.atelier.items
        : [];
    const depuisVue = itemsAtelier.find(
      (it) => it && it.meta && it.meta.type === "commande" && it.id === commandeId
    );
    if (depuisVue) {
      return {
        id: depuisVue.id,
        etat: depuisVue.meta.etat,
        classee: Boolean(depuisVue.meta.classee),
      };
    }
    return null;
  }

  function texteStatutProposition(typeProp, ident, etatBrut, classee = false) {
    const morceaux = [];
    if (typeProp === "idee") {
      morceaux.push("Idée gardée");
    } else if (typeProp === "analyse") {
      morceaux.push("Analyse lancée");
    } else if (typeProp === "etude") {
      morceaux.push("Étude préparée");
    } else {
      morceaux.push("Commande créée");
    }
    if (ident) morceaux.push(ident);
    const etatLisible =
      typeProp === "idee"
        ? libelleEtatIdee(etatBrut)
        : libelleEtatCommande(etatBrut, { classee });
    if (etatLisible) morceaux.push(etatLisible);
    return morceaux.join(" · ");
  }

  function construireStatutPropositionExecutee(resultat, typeProp) {
    const res = resultat && typeof resultat === "object" ? resultat : {};
    const ident = res.commande_id || res.idee_id || res.id || "";
    const cmdActuelle = typeProp !== "idee" && ident ? trouverCommandeCourante(ident) : null;
    const etatEffectif = cmdActuelle && cmdActuelle.etat ? cmdActuelle.etat : res.etat || "";
    const classeeEffective = cmdActuelle ? Boolean(cmdActuelle.classee) : Boolean(res.classee);

    const spanEtat = h(
      "span",
      { class: "proposition-etat" },
      texteStatutProposition(typeProp, ident, etatEffectif, classeeEffective)
    );
    const attrsBloc = {
      class: "proposition-resultat",
      "data-proposition-type": typeProp || "",
    };
    if (typeProp !== "idee" && ident) {
      attrsBloc["data-commande-id"] = ident;
    }
    const bloc = h("div", attrsBloc, spanEtat);
    if (typeProp !== "idee" && ident) {
      bloc.append(
        h(
          "button",
          {
            type: "button",
            class: "lien-commande",
            onclick: () => ouvrirCommandeDansAtelier(ident),
          },
          "Voir dans l'Atelier"
        )
      );
    }
    return bloc;
  }

  function majStatutsPropositionsExecutees() {
    if (!messagesAssistantEl) return;
    messagesAssistantEl.querySelectorAll(".proposition-resultat[data-commande-id]").forEach((bloc) => {
      const ident = bloc.dataset.commandeId;
      const typeProp = bloc.dataset.propositionType || "commande";
      const cmdActuelle = trouverCommandeCourante(ident);
      if (!cmdActuelle || !cmdActuelle.etat) return;
      const spanEtat = bloc.querySelector(".proposition-etat");
      if (spanEtat) {
        spanEtat.textContent = texteStatutProposition(
          typeProp,
          ident,
          cmdActuelle.etat,
          Boolean(cmdActuelle.classee)
        );
      }
    });
  }

  function rendreCarteProposition(prop, { conversationId, tourId, index, actionExistante = null }) {
    const type = String((prop && prop.type) || "");
    const carte = h("article", {
      class: "carte-proposition",
      "data-proposition-type": type,
      "data-proposition-index": String(index),
    });

    const metaBits = [libelleTypeProposition(type)];
    if (prop.depot) metaBits.push(`Dépôt : ${prop.depot}`);
    if (type === "commande") metaBits.push("voie normale");
    if (type === "analyse" && prop.cible && typeof prop.cible === "object") {
      if (prop.cible.depot) metaBits.push(`Dépôt : ${prop.cible.depot}`);
      if (prop.cible.document) metaBits.push(`Document : ${prop.cible.document}`);
    }
    if (type === "analyse") {
      const ags = Array.isArray(prop.agents) && prop.agents.length ? prop.agents.join(", ") : "codex, antigravity";
      metaBits.push(`Agents : ${ags}`);
    }

    carte.append(h("div", { class: "proposition-entete" }, metaBits.join(" · ")));

    const corps = h("div", { class: "proposition-corps" });
    if (type === "idee") {
      corps.append(h("p", { class: "proposition-texte" }, prop.texte || ""));
    } else if (type === "commande") {
      if (prop.titre) corps.append(h("p", { class: "proposition-titre" }, prop.titre));
      corps.append(h("p", { class: "proposition-texte" }, prop.texte || ""));
    } else if (type === "analyse") {
      corps.append(h("p", { class: "proposition-texte" }, prop.question || ""));
      if (prop.cible && Array.isArray(prop.cible.chemins) && prop.cible.chemins.length) {
        corps.append(
          h("p", { class: "proposition-chemins" }, `Chemins : ${prop.cible.chemins.join(", ")}`)
        );
      }
    } else if (type === "etude") {
      corps.append(h("p", { class: "proposition-texte" }, prop.question || ""));
    } else {
      corps.append(h("pre", { class: "texte-brut" }, JSON.stringify(prop, null, 2)));
    }
    carte.append(corps);

    const pied = h("div", { class: "proposition-pied" });
    const resultatExistant =
      actionExistante && typeof actionExistante === "object"
        ? actionExistante.resultat || actionExistante
        : null;

    if (resultatExistant && (resultatExistant.id || resultatExistant.commande_id || resultatExistant.idee_id)) {
      const btnFait = h(
        "button",
        { type: "button", class: "geste", disabled: true },
        libelleBoutonProposition(type)
      );
      pied.append(btnFait, construireStatutPropositionExecutee(resultatExistant, type));
      carte.append(pied);
      return carte;
    }

    const btn = h(
      "button",
      {
        type: "button",
        class: "geste geste-accent",
        disabled: !conversationId || !tourId,
      },
      libelleBoutonProposition(type)
    );
    const zoneMsg = h("div", { class: "proposition-message", role: "status", hidden: true });

    btn.addEventListener("click", async () => {
      if (btn.disabled || !conversationId || !tourId) return;
      btn.disabled = true;
      btn.textContent = "Exécution…";
      zoneMsg.hidden = true;
      zoneMsg.replaceChildren();
      try {
        const res = await apiRequete("/api/assistant/propositions/executer", {
          method: "POST",
          body: {
            conversation_id: conversationId,
            tour_id: tourId,
            index,
          },
        });
        btn.textContent = libelleBoutonProposition(type);
        zoneMsg.replaceChildren(construireStatutPropositionExecutee(res.resultat, type));
        zoneMsg.hidden = false;
        await rafraichirVue({ forcer: true });
        if (assistantConversationId === conversationId && !lecteurFluxActif) {
          chargerConversationAssistant(conversationId, { silencieux: true });
        }
      } catch (err) {
        if (err.code === "EXECUTION_INCERTAINE") {
          btn.textContent = "État incertain";
          zoneMsg.replaceChildren(
            h(
              "p",
              { class: "msg-erreur-inline", role: "alert" },
              "L'exécution précédente s'est interrompue dans un état incertain. Aucun nouvel essai automatique n'est lancé : vérifie le résultat avant d'agir."
            )
          );
          zoneMsg.hidden = false;
          return;
        }
        btn.disabled = false;
        btn.textContent = libelleBoutonProposition(type);
        zoneMsg.replaceChildren(h("p", { class: "msg-erreur-inline", role: "alert" }, err.message));
        zoneMsg.hidden = false;
      }
    });

    pied.append(btn, zoneMsg);
    carte.append(pied);
    return carte;
  }

  function demarrerResumeRapport(commandeId, titre = "") {
    if (!assistantDisponible) {
      avis("L'assistant n'est pas disponible sur ce poste.");
      return;
    }
    if (tourAssistantOccupe()) {
      avis("Un tour est déjà en cours dans cette conversation.");
      return;
    }
    ouvrirPanneauAssistant(document.activeElement);
    const libelle = titre ? ` (« ${titre} »)` : "";
    const msg = `Résume le rapport ${commandeId}${libelle}.`;
    envoyerMessageAssistant(msg);
  }

  function rendreCommandesLiees(commandes) {
    if (!commandesLieesEl) return;
    const liste = Array.isArray(commandes) ? commandes : [];
    if (!liste.length) {
      commandesLieesEl.hidden = true;
      commandesLieesEl.replaceChildren();
      return;
    }
    const cartes = liste.map((cmd) => {
      const etat = String(cmd.etat || "");
      const nature = cmd.nature === "etude" ? "Étude" : cmd.nature === "analyse" ? "Analyse" : "Commande";
      const classee = Boolean(cmd.classee);
      const statutTxt = libelleEtatCommande(etat, { classee });

      const actions = [];
      if (etat === "rapport_pret") {
        actions.push(
          h(
            "button",
            {
              type: "button",
              class: "geste",
              onclick: () => ouvrirVueRapportCommande(cmd.id, cmd.titre || cmd.id),
            },
            "Lire le rapport"
          )
        );
        if (assistantDisponible) {
          actions.push(
            h(
              "button",
              {
                type: "button",
                class: "geste geste-accent",
                "data-action": "resumer-rapport",
                disabled: tourAssistantOccupe(),
                onclick: () => demarrerResumeRapport(cmd.id, cmd.titre || ""),
              },
              "Résumer le rapport"
            )
          );
        }
        if (!classee) {
          const btnCls = h(
            "button",
            {
              type: "button",
              class: "geste",
              onclick: async () => {
                btnCls.disabled = true;
                try {
                  const body = typeof cmd.revision === "number" ? { revision: cmd.revision } : {};
                  await apiRequete(`/api/commandes/${encodeURIComponent(cmd.id)}/classer`, {
                    method: "POST",
                    body,
                  });
                  avis("Rapport classé.");
                  await rafraichirVue({ forcer: true });
                  if (assistantConversationId) {
                    chargerConversationAssistant(assistantConversationId, { silencieux: true });
                  }
                } catch (err) {
                  avis(err.message);
                  btnCls.disabled = false;
                }
              },
            },
            "Classer"
          );
          actions.push(btnCls);
        }
      } else if (etat === "etude_plan_propose") {
        actions.push(
          h(
            "button",
            {
              type: "button",
              class: "geste geste-accent",
              onclick: () => ouvrirVuePlanEtude(cmd.id, cmd.titre || cmd.id),
            },
            "Voir le plan d'étude"
          )
        );
      } else {
        actions.push(
          h(
            "button",
            {
              type: "button",
              class: "geste",
              onclick: () => ouvrirCommandeDansAtelier(cmd.id),
            },
            "Voir dans l'Atelier"
          )
        );
      }

      return h(
        "article",
        {
          class: "carte-commande-liee" + (etat === "rapport_pret" && !classee ? " rapport-pret" : ""),
          "data-commande-id": cmd.id || "",
          "data-commande-etat": etat,
        },
        h("div", { class: "commande-liee-meta" }, `${nature} · ${cmd.depot || "—"} · ${statutTxt}`),
        h("p", { class: "commande-liee-titre" }, cmd.titre || cmd.id || ""),
        h("div", { class: "commande-liee-actions" }, ...actions)
      );
    });

    commandesLieesEl.replaceChildren(
      h("h3", { class: "commandes-liees-titre" }, "Orchestrations liées"),
      ...cartes
    );
    commandesLieesEl.hidden = false;
  }

  function rendreTourStocke(tour, conversationId) {
    const article = h("article", {
      class: "assistant-tour",
      "data-tour-id": tour.tour_id || "",
    });
    if (tour.question) {
      article.append(h("div", { class: "tour-question" }, tour.question));
    }

    const reponseZone = h("div", { class: "tour-reponse" });
    const sources = Array.isArray(tour.sources) ? tour.sources : [];
    if (sources.length) {
      const nb = sources.length;
      reponseZone.append(
        h("p", { class: "tour-lectures" }, `${nb} fichier${nb > 1 ? "s" : ""} lu${nb > 1 ? "s" : ""}`)
      );
    }

    const blocs = h("div", { class: "tour-blocs md-contenu", "aria-live": "polite" });
    if (tour.reponse) {
      blocs.append(rendreMarkdown(tour.reponse, { onSource: ouvrirSource }));
    } else if (tour.etat === "arrete") {
      blocs.append(h("p", { class: "detail" }, "Tour arrêté."));
    } else if (tour.etat === "erreur") {
      blocs.append(h("p", { class: "msg-erreur-inline", role: "alert" }, tour.erreur || "Erreur pendant le tour."));
    }
    reponseZone.append(blocs);

    const props = Array.isArray(tour.propositions) ? tour.propositions : [];
    const actionsMap = tour.actions && typeof tour.actions === "object" ? tour.actions : {};
    if (props.length) {
      const listeProps = h(
        "div",
        { class: "tour-propositions" },
        ...props.map((prop, idx) =>
          rendreCarteProposition(prop, {
            conversationId,
            tourId: tour.tour_id,
            index: idx,
            actionExistante: actionsMap[String(idx)] || null,
          })
        )
      );
      reponseZone.append(listeProps);
    }

    article.append(reponseZone);
    return article;
  }

  function rendreConversationComplete(conv) {
    if (!messagesAssistantEl || !videAssistantEl) return;
    assistantConversationData = conv;
    const tours = Array.isArray(conv && conv.tours) ? conv.tours : [];
    const cid = (conv && (conv.id || conv.conversation_id)) || assistantConversationId;
    if (!tours.length && !lecteurFluxActif) {
      videAssistantEl.hidden = false;
      messagesAssistantEl.replaceChildren();
    } else {
      videAssistantEl.hidden = true;
      const toursTermines = tours.filter((t) => t.etat !== "en_cours" && t.etat !== "lancement");
      messagesAssistantEl.replaceChildren(...toursTermines.map((t) => rendreTourStocke(t, cid)));
    }
    rendreCommandesLiees(conv && conv.commandes);
  }

  function creerDomTourEnCours(question, tourId = "") {
    const article = h("article", {
      class: "assistant-tour assistant-tour-actif",
      "data-tour-id": tourId,
    });
    if (question) {
      article.append(h("div", { class: "tour-question" }, question));
    }
    const lectureLigne = h("p", { class: "tour-lectures" }, "Message reçu, l'assistant démarre…");
    const blocsValides = h("div", { class: "tour-blocs md-contenu", "aria-live": "polite" });
    const blocEnCours = h("div", { class: "tour-en-cours md-contenu", "aria-live": "off" });
    const zoneProps = h("div", { class: "tour-propositions", hidden: true });
    const reponseZone = h("div", { class: "tour-reponse" }, lectureLigne, blocsValides, blocEnCours, zoneProps);
    article.append(reponseZone);
    return {
      article,
      lectureLigne,
      blocsValides,
      blocEnCours,
      zoneProps,
      nbBlocsRendus: 0,
    };
  }

  function majDomTourEnCours(dom, etatFlux, { conversationId = null, tourId = null } = {}) {
    if (!dom) return;
    if (etatFlux.lecturesCount > 0) {
      const nb = etatFlux.lecturesCount;
      const suffixe = etatFlux.derniereLecture ? ` · ${etatFlux.derniereLecture}` : "";
      dom.lectureLigne.textContent = `${nb} fichier${nb > 1 ? "s" : ""} lu${nb > 1 ? "s" : ""}${suffixe}`;
    } else if (etatFlux.accuse) {
      dom.lectureLigne.textContent = etatFlux.accuse;
    }

    if (etatFlux.texteFlux) {
      const { blocs, reste } = extraireBlocsComplets(etatFlux.texteFlux);
      // Annonce aria-live="polite" uniquement lorsqu'un bloc complet est terminé (jamais par mot)
      while (dom.nbBlocsRendus < blocs.length) {
        const blocEl = h("div", { class: "tour-bloc-fini" });
        blocEl.append(rendreMarkdown(blocs[dom.nbBlocsRendus], { onSource: ouvrirSource }));
        dom.blocsValides.append(blocEl);
        dom.nbBlocsRendus += 1;
      }
      if (reste.trim()) {
        dom.blocEnCours.replaceChildren(rendreMarkdown(reste, { onSource: ouvrirSource }));
      } else {
        dom.blocEnCours.replaceChildren();
      }
    }

    if (etatFlux.etat === "erreur" && etatFlux.erreur) {
      dom.blocEnCours.replaceChildren(
        h("p", { class: "msg-erreur-inline", role: "alert" }, etatFlux.erreur)
      );
    } else if (etatFlux.etat === "arrete") {
      dom.blocEnCours.replaceChildren(h("p", { class: "detail" }, "Tour arrêté."));
    }

    if (etatFlux.propositions && etatFlux.propositions.length && conversationId && tourId) {
      dom.zoneProps.replaceChildren(
        ...etatFlux.propositions.map((prop, idx) =>
          rendreCarteProposition(prop, { conversationId, tourId, index: idx })
        )
      );
      dom.zoneProps.hidden = false;
    }
    defilerBasAssistant();
  }

  function arreterLecteurFlux() {
    if (!lecteurFluxActif) return;
    const ancien = lecteurFluxActif;
    lecteurFluxActif = null;
    clearTimeout(ancien.timer);
    if (ancien.controleur) ancien.controleur.abort();
    majBarreTourActif(false);
  }

  function demarrerLecteurFlux(conversationId, tourId, { question = "", domExistant = null } = {}) {
    if (
      lecteurFluxActif &&
      lecteurFluxActif.conversationId === conversationId &&
      lecteurFluxActif.tourId === tourId
    ) {
      return;
    }
    arreterLecteurFlux();

    const jeton = ++compteurLecteurFlux;
    const dom = domExistant || creerDomTourEnCours(question, tourId);
    if (!domExistant && messagesAssistantEl) {
      if (videAssistantEl) videAssistantEl.hidden = true;
      messagesAssistantEl.append(dom.article);
      defilerBasAssistant();
    } else if (dom.article) {
      dom.article.dataset.tourId = tourId;
    }

    const lecteur = {
      jeton,
      conversationId,
      tourId,
      etatFlux: creerEtatFlux(0),
      nbErreurs: 0,
      timer: null,
      controleur: null,
      enVol: false,
      sonderMaintenant: null,
      dom,
    };
    lecteurFluxActif = lecteur;
    ecrireSessionAssistant({ conversation_id: conversationId, tour_id: tourId });
    majBarreTourActif(true, "L'assistant réfléchit…");

    function planifierProchain(delaiMs) {
      if (!lecteurFluxActif || lecteurFluxActif.jeton !== jeton) return;
      clearTimeout(lecteur.timer);
      lecteur.timer = setTimeout(sonder, delaiMs);
    }

    async function sonder() {
      if (!lecteurFluxActif || lecteurFluxActif.jeton !== jeton) return;
      if (lecteur.enVol) return;
      lecteur.enVol = true;
      const controleur = new AbortController();
      lecteur.controleur = controleur;
      try {
        const url =
          `/api/assistant/conversations/${encodeURIComponent(conversationId)}` +
          `/tours/${encodeURIComponent(tourId)}/evenements?apres=${lecteur.etatFlux.curseur}`;
        const data = await apiRequete(url, { signal: controleur.signal });
        if (!lecteurFluxActif || lecteurFluxActif.jeton !== jeton || controleur.signal.aborted) return;

        lecteur.nbErreurs = 0;
        lecteur.etatFlux = fusionnerEvenementsFlux(
          lecteur.etatFlux,
          data.evenements,
          data.curseur,
          Boolean(data.fini)
        );
        majDomTourEnCours(lecteur.dom, lecteur.etatFlux, { conversationId, tourId });

        if (lecteur.etatFlux.fini) {
          ecrireSessionAssistant({ conversation_id: conversationId, tour_id: null });
          arreterLecteurFlux();
          await chargerConversationAssistant(conversationId, { silencieux: true });
          defilerBasAssistant();
          return;
        }
        majBarreTourActif(true, "L'assistant répond…");
        planifierProchain(calculerDelaiReprise(0, document.hidden));
      } catch (err) {
        if (!lecteurFluxActif || lecteurFluxActif.jeton !== jeton || controleur.signal.aborted) return;
        if (err.code === "ASSISTANT_INDISPONIBLE" || err.status === 503) {
          majDisponibiliteAssistant(false);
          arreterLecteurFlux();
          return;
        }
        if (err.status === 400 || err.status === 404) {
          lecteur.etatFlux = fusionnerEvenementsFlux(lecteur.etatFlux, [
            { type: "erreur", contenu: err.message },
          ]);
          majDomTourEnCours(lecteur.dom, lecteur.etatFlux, { conversationId, tourId });
          ecrireSessionAssistant({ conversation_id: conversationId, tour_id: null });
          arreterLecteurFlux();
          return;
        }
        // Erreur réseau : reprise au même curseur avec attente croissante plafonnée à 5 s
        lecteur.nbErreurs += 1;
        const attente = calculerDelaiReprise(lecteur.nbErreurs, document.hidden);
        majBarreTourActif(true, `Reprise dans ${(attente / 1000).toFixed(1)} s…`);
        planifierProchain(attente);
      } finally {
        lecteur.enVol = false;
      }
    }

    lecteur.sonderMaintenant = () => {
      if (!lecteurFluxActif || lecteurFluxActif.jeton !== jeton || lecteur.enVol) return;
      clearTimeout(lecteur.timer);
      sonder();
    };

    sonder();
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && lecteurFluxActif && typeof lecteurFluxActif.sonderMaintenant === "function") {
      lecteurFluxActif.sonderMaintenant();
    }
  });

  async function chargerListeConversations() {
    if (!listeConversationsEl || !assistantDisponible) return;
    try {
      const res = await apiRequete("/api/assistant/conversations");
      const convs = Array.isArray(res.conversations) ? res.conversations : [];
      if (!convs.length) {
        listeConversationsEl.replaceChildren(
          h("li", { class: "assistant-hist-vide" }, "Aucune conversation enregistrée.")
        );
        return;
      }
      listeConversationsEl.replaceChildren(
        ...convs.map((c) => {
          const cid = c.id || c.conversation_id || "";
          const titre = c.titre || cid || "Conversation";
          const actif = cid && cid === assistantConversationId;
          return h(
            "li",
            {},
            h(
              "button",
              {
                type: "button",
                class: "assistant-hist-item" + (actif ? " active" : ""),
                onclick: async () => {
                  if (zoneHistoriqueAssistant) zoneHistoriqueAssistant.hidden = true;
                  if (btnHistoriqueAssistant) btnHistoriqueAssistant.setAttribute("aria-expanded", "false");
                  await chargerConversationAssistant(cid);
                },
              },
              h("span", { class: "assistant-hist-titre" }, titre),
              c.modifie_le || c.cree_le
                ? h("span", { class: "assistant-hist-date" }, dateConversation(c.modifie_le || c.cree_le))
                : null
            )
          );
        })
      );
    } catch (err) {
      if (err.code === "ASSISTANT_INDISPONIBLE" || err.status === 503) {
        majDisponibiliteAssistant(false);
        return;
      }
      listeConversationsEl.replaceChildren(h("li", { class: "msg-erreur-inline" }, err.message));
    }
  }

  function dateConversation(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleString("fr-FR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  }

  async function chargerConversationAssistant(conversationId, { silencieux = false } = {}) {
    if (!conversationId || !RE_IDENT_ASSISTANT.test(conversationId)) return;
    const changement = conversationId !== assistantConversationId;
    // Un simple rechargement ne doit pas effacer le message en train de partir.
    if (!changement && envoiAssistantEnCours) return;
    if (changement) {
      generationConversation += 1;
      envoiAssistantEnCours = false;
      majControlesEnvoiAssistant();
    }
    const generation = generationConversation;
    try {
      const res = await apiRequete(`/api/assistant/conversations/${encodeURIComponent(conversationId)}`);
      if (generation !== generationConversation || envoiAssistantEnCours) return;
      const conv = res.conversation || {};
      assistantConversationId = conversationId;
      majDisponibiliteAssistant(true);

      const tourActifId =
        typeof conv.tour_actif === "string" && RE_IDENT_ASSISTANT.test(conv.tour_actif)
          ? conv.tour_actif
          : null;
      const lecteurGarde =
        lecteurFluxActif &&
        lecteurFluxActif.conversationId === conversationId &&
        lecteurFluxActif.tourId === tourActifId;
      if (!lecteurGarde) arreterLecteurFlux();
      rendreConversationComplete(conv);
      if (lecteurGarde && messagesAssistantEl) {
        messagesAssistantEl.append(lecteurFluxActif.dom.article);
      }
      ecrireSessionAssistant({
        conversation_id: conversationId,
        tour_id: tourActifId,
      });

      if (tourActifId) {
        const tours = Array.isArray(conv.tours) ? conv.tours : [];
        const tourActifObj = tours.find((t) => t.tour_id === tourActifId) || {};
        demarrerLecteurFlux(conversationId, tourActifId, {
          question: tourActifObj.question || "",
        });
      }
    } catch (err) {
      if (err.code === "ASSISTANT_INDISPONIBLE" || err.status === 503) {
        majDisponibiliteAssistant(false);
        return;
      }
      if (err.status === 404) {
        ecrireSessionAssistant({ conversation_id: null });
        if (!silencieux) avis("Conversation introuvable.");
        return;
      }
      if (!silencieux) avis(err.message);
    }
  }

  async function envoyerMessageAssistant(messageExplicite = null) {
    if (!assistantDisponible) return;
    if (tourAssistantOccupe()) return;
    const texte =
      typeof messageExplicite === "string"
        ? messageExplicite.trim()
        : saisieAssistantEl
          ? saisieAssistantEl.value.trim()
          : "";
    if (!texte) return;

    // Verrou partagé posé avant toute attente réseau (Entrée, bouton, exemples, Résumer le rapport)
    envoiAssistantEnCours = true;
    const generation = generationConversation;
    const textePrecedent = saisieAssistantEl ? saisieAssistantEl.value : "";
    if (saisieAssistantEl && messageExplicite === null) {
      saisieAssistantEl.value = "";
    }

    // Accusé immédiat affiché avant la réponse du serveur (< 200 ms)
    if (videAssistantEl) videAssistantEl.hidden = true;
    const domOptimiste = creerDomTourEnCours(texte);
    if (messagesAssistantEl) {
      messagesAssistantEl.append(domOptimiste.article);
      defilerBasAssistant();
    }
    majBarreTourActif(true, "Envoi de la demande…");

    try {
      const payload = { message: texte };
      if (assistantConversationId) payload.conversation_id = assistantConversationId;
      const res = await apiRequete("/api/assistant/tours", {
        method: "POST",
        body: payload,
      });
      // Massi est passé à autre chose : le tour continue, il reste dans l'historique.
      if (generation !== generationConversation) return;
      assistantConversationId = res.conversation_id;
      demarrerLecteurFlux(res.conversation_id, res.tour_id, {
        question: texte,
        domExistant: domOptimiste,
      });
    } catch (err) {
      if (generation !== generationConversation) return;
      envoiAssistantEnCours = false;
      majBarreTourActif(false);
      if (err.code === "ASSISTANT_INDISPONIBLE" || err.status === 503) {
        majDisponibiliteAssistant(false);
      }
      domOptimiste.lectureLigne.textContent = "Envoi impossible";
      domOptimiste.blocEnCours.replaceChildren(
        h("p", { class: "msg-erreur-inline", role: "alert" }, err.message)
      );
      // Rend le texte saisi à Massi en cas d'échec
      if (saisieAssistantEl && messageExplicite === null && !saisieAssistantEl.value) {
        saisieAssistantEl.value = textePrecedent;
      }
    } finally {
      if (generation === generationConversation) {
        envoiAssistantEnCours = false;
        majControlesEnvoiAssistant();
      }
    }
  }

  function nouvelleConversationAssistant() {
    generationConversation += 1;
    arreterLecteurFlux();
    envoiAssistantEnCours = false;
    assistantConversationId = null;
    assistantConversationData = null;
    ecrireSessionAssistant({ conversation_id: null });
    if (messagesAssistantEl) messagesAssistantEl.replaceChildren();
    if (commandesLieesEl) {
      commandesLieesEl.replaceChildren();
      commandesLieesEl.hidden = true;
    }
    if (videAssistantEl) videAssistantEl.hidden = false;
    if (zoneHistoriqueAssistant) zoneHistoriqueAssistant.hidden = true;
    if (btnHistoriqueAssistant) btnHistoriqueAssistant.setAttribute("aria-expanded", "false");
    majControlesEnvoiAssistant();
    if (saisieAssistantEl && !saisieAssistantEl.disabled) saisieAssistantEl.focus();
  }

  function ouvrirPanneauAssistant(origine = null) {
    if (!panneauAssistantEl) return;
    if (!assistantOuvert) {
      declencheurAssistant = origine || document.activeElement;
    }
    fermerLentille(false);
    fermerPorte(false);
    assistantOuvert = true;
    panneauAssistantEl.hidden = false;
    document.body.classList.add("assistant-ouvert");
    if (btnOuvrirAssistantCentre) btnOuvrirAssistantCentre.setAttribute("aria-expanded", "true");
    majModePanneauAssistant();
    placer();
    if (saisieAssistantEl && !saisieAssistantEl.disabled) {
      saisieAssistantEl.focus();
    } else if (btnFermerAssistant) {
      btnFermerAssistant.focus();
    }
    if (assistantDisponible && !assistantConversationId) {
      const sauve = lireSessionAssistant();
      if (sauve && sauve.conversation_id) {
        chargerConversationAssistant(sauve.conversation_id, {
          silencieux: true,
        });
      }
    }
  }

  function fermerPanneauAssistant(rendreFocus = true) {
    if (!panneauAssistantEl || !assistantOuvert) return;
    // Échap / Fermer masque le panneau SANS arrêter le tour actif
    assistantOuvert = false;
    panneauAssistantEl.hidden = true;
    document.body.classList.remove("assistant-ouvert");
    if (btnOuvrirAssistantCentre) btnOuvrirAssistantCentre.setAttribute("aria-expanded", "false");
    majModePanneauAssistant();
    placer();
    const cible = declencheurAssistant;
    declencheurAssistant = null;
    if (rendreFocus) {
      if (cible && document.contains(cible) && typeof cible.focus === "function") {
        cible.focus();
      } else if (btnOuvrirAssistantCentre && document.contains(btnOuvrirAssistantCentre)) {
        btnOuvrirAssistantCentre.focus();
      }
    }
  }

  if (panneauAssistantEl) {
    panneauAssistantEl.addEventListener("keydown", (e) => {
      if (e.key !== "Tab" || !assistantOuvert || !estPanneauAssistantPleinEcran()) return;
      if (paletteEl && paletteEl.open) return;
      const focusables = elementsFocusablesPanneau();
      if (!focusables.length) return;
      const premier = focusables[0];
      const dernier = focusables[focusables.length - 1];
      const actif = document.activeElement;
      if (e.shiftKey) {
        if (actif === premier || !panneauAssistantEl.contains(actif)) {
          e.preventDefault();
          dernier.focus();
        }
      } else if (actif === dernier || !panneauAssistantEl.contains(actif)) {
        e.preventDefault();
        premier.focus();
      }
    });
  }

  if (btnOuvrirAssistantCentre) {
    btnOuvrirAssistantCentre.addEventListener("click", () => {
      if (assistantOuvert) fermerPanneauAssistant(true);
      else ouvrirPanneauAssistant(btnOuvrirAssistantCentre);
    });
  }
  if (btnFermerAssistant) {
    btnFermerAssistant.addEventListener("click", () => fermerPanneauAssistant(true));
  }
  if (btnNouveauAssistant) {
    btnNouveauAssistant.addEventListener("click", nouvelleConversationAssistant);
  }
  if (btnHistoriqueAssistant && zoneHistoriqueAssistant) {
    btnHistoriqueAssistant.addEventListener("click", async () => {
      const seraOuvert = zoneHistoriqueAssistant.hidden;
      zoneHistoriqueAssistant.hidden = !seraOuvert;
      btnHistoriqueAssistant.setAttribute("aria-expanded", String(seraOuvert));
      if (seraOuvert) {
        await chargerListeConversations();
      }
    });
  }
  if (btnArreterTour) {
    btnArreterTour.addEventListener("click", async () => {
      if (!lecteurFluxActif) return;
      const { conversationId, tourId } = lecteurFluxActif;
      btnArreterTour.disabled = true;
      try {
        await apiRequete(
          `/api/assistant/conversations/${encodeURIComponent(conversationId)}/tours/${encodeURIComponent(tourId)}/arreter`,
          { method: "POST", body: {} }
        );
        avis("Arrêt du tour demandé.");
      } catch (err) {
        avis(err.message);
      } finally {
        btnArreterTour.disabled = false;
      }
    });
  }
  if (formAssistantEl) {
    formAssistantEl.addEventListener("submit", (e) => {
      e.preventDefault();
      envoyerMessageAssistant();
    });
  }
  if (saisieAssistantEl) {
    saisieAssistantEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        envoyerMessageAssistant();
      }
    });
  }
  document.querySelectorAll(".assistant-exemple").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (tourAssistantOccupe()) return;
      const exemple = btn.dataset.exemple || btn.textContent || "";
      if (saisieAssistantEl && !saisieAssistantEl.disabled) {
        saisieAssistantEl.value = exemple;
        saisieAssistantEl.focus();
      }
    });
  });

  // Reprise silencieuse de la session (identifiants seuls dans sessionStorage, flux relu depuis 0)
  const sessionInit = lireSessionAssistant();
  if (sessionInit && sessionInit.conversation_id && assistantDisponible) {
    chargerConversationAssistant(sessionInit.conversation_id, {
      silencieux: true,
    });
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
      const cible = declencheur;
      declencheur = null;
      if (cible && document.contains(cible)) cible.focus();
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
      if (assistantOuvert) {
        fermerPanneauAssistant(true);
        return;
      }
      if (ouverte) fermerLentille(true);
      else if (porteOuverte !== null) fermerPorte(true);
      return;
    }
    if (saisie || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key.toLowerCase() === "a") {
      e.preventDefault();
      if (assistantOuvert) fermerPanneauAssistant(true);
      else ouvrirPanneauAssistant(document.activeElement);
      return;
    }
    if (assistantOuvert && estPanneauAssistantPleinEcran()) return;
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

  function signatureCommandesLiees(liste) {
    if (!Array.isArray(liste)) return "";
    return liste
      .map((c) => `${c.id || ""}:${c.etat || ""}:${c.classee ? 1 : 0}:${c.revision ?? ""}`)
      .join("|");
  }

  function synchroniserCommandesLieesDepuisVue(d) {
    if (!assistantConversationId || !d || !d.stations || !d.stations.atelier) return;
    const items = Array.isArray(d.stations.atelier.items) ? d.stations.atelier.items : [];
    const depuisVue = items
      .filter((it) => it && it.meta && it.meta.type === "commande" && it.meta.conversation_id === assistantConversationId)
      .map((it) => ({
        id: it.id,
        titre: it.quoi,
        depot: it.meta.depot,
        nature: it.meta.nature,
        etat: it.meta.etat,
        classee: Boolean(it.meta.classee),
        revision: it.meta.revision,
      }));
    const existantes = (assistantConversationData && Array.isArray(assistantConversationData.commandes))
      ? assistantConversationData.commandes
      : [];
    const parId = new Map();
    for (const c of existantes) {
      if (c && c.id) parId.set(c.id, { ...c });
    }
    for (const c of depuisVue) {
      if (c && c.id) parId.set(c.id, { ...(parId.get(c.id) || {}), ...c });
    }
    const fusionnees = [...parId.values()];
    const change = signatureCommandesLiees(fusionnees) !== signatureCommandesLiees(existantes);
    if (change) {
      if (assistantConversationData) {
        assistantConversationData = { ...assistantConversationData, commandes: fusionnees };
      }
      rendreCommandesLiees(fusionnees);
    }
    majStatutsPropositionsExecutees();
  }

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
    if (typeof d.assistant_disponible === "boolean") {
      majDisponibiliteAssistant(d.assistant_disponible);
    }
    synchroniserCommandesLieesDepuisVue(d);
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
    majModePanneauAssistant();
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
