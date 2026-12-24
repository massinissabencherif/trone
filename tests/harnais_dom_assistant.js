"use strict";

/* Harnais DOM minimal pur Node (zéro dépendance) pour exécuter le vrai `src/trone/web/static/app.js`.
 * Fournit un DOM fidèle à `index.html`, des minuteries contrôlées, `sessionStorage`, `fetch`,
 * `AbortController`, le focus, les événements claviers/scroll et la visibilité.
 */

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const APP_JS_PATH = path.resolve(__dirname, "..", "src", "trone", "web", "static", "app.js");

function camelCase(str) {
  return str.replace(/-([a-z0-9])/g, (_, c) => c.toUpperCase());
}

function kebabCase(str) {
  return str.replace(/[A-Z]/g, (c) => "-" + c.toLowerCase());
}

function creerClassList(el) {
  function lire() {
    return (el._className || "").trim().split(/\s+/).filter(Boolean);
  }
  function ecrire(arr) {
    el._className = arr.join(" ");
  }
  return {
    add(...noms) {
      const s = new Set(lire());
      for (const n of noms) if (n) s.add(n);
      ecrire([...s]);
    },
    remove(...noms) {
      const s = new Set(lire());
      for (const n of noms) s.delete(n);
      ecrire([...s]);
    },
    toggle(nom, force) {
      const s = new Set(lire());
      const present = s.has(nom);
      const cible = force === undefined ? !present : Boolean(force);
      if (cible) s.add(nom);
      else s.delete(nom);
      ecrire([...s]);
      return cible;
    },
    contains(nom) {
      return lire().includes(nom);
    },
  };
}

function matcherSimple(el, sel) {
  if (!el || el.nodeType !== 1) return false;
  let reste = sel.trim();
  if (!reste) return false;

  // Pseudo :not(...)
  const notMatches = [];
  reste = reste.replace(/:not\(([^)]+)\)/g, (_, inner) => {
    notMatches.push(inner.trim());
    return "";
  });
  for (const nm of notMatches) {
    if (matcherSimple(el, nm)) return false;
  }

  // Attributs [k="v"] ou [k]
  const attrRe = /\[([^\s=\]]+)(?:=["']?([^"'\]]*)["']?)?\]/g;
  let m;
  while ((m = attrRe.exec(reste)) !== null) {
    const k = m[1];
    const v = m[2];
    if (v === undefined) {
      if (!el.hasAttribute(k)) return false;
    } else if (el.getAttribute(k) !== v) {
      return false;
    }
  }
  reste = reste.replace(attrRe, "");

  // Tag, #id, .class
  const idMatch = /#([A-Za-z0-9_-]+)/.exec(reste);
  if (idMatch && el.id !== idMatch[1]) return false;
  reste = reste.replace(/#[A-Za-z0-9_-]+/g, "");

  const classes = [];
  const clsRe = /\.([A-Za-z0-9_-]+)/g;
  while ((m = clsRe.exec(reste)) !== null) {
    classes.push(m[1]);
  }
  for (const c of classes) {
    if (!el.classList.contains(c)) return false;
  }
  reste = reste.replace(/\.[A-Za-z0-9_-]+/g, "").trim();

  if (reste && reste !== "*") {
    if (el.tagName.toLowerCase() !== reste.toLowerCase()) return false;
  }
  return true;
}

function matcherSelecteur(el, selecteur) {
  const branches = selecteur.split(",").map((s) => s.trim()).filter(Boolean);
  for (const branche of branches) {
    const parties = branche.split(/\s+/).filter(Boolean);
    if (!parties.length) continue;
    if (!matcherSimple(el, parties[parties.length - 1])) continue;
    let courant = el.parentNode;
    let idx = parties.length - 2;
    while (idx >= 0 && courant) {
      if (courant.nodeType === 1 && matcherSimple(courant, parties[idx])) {
        idx -= 1;
      }
      courant = courant.parentNode;
    }
    if (idx < 0) return true;
  }
  return false;
}

class FakeNode {
  constructor(ownerDocument, nodeType, tagName = null, text = "") {
    this.ownerDocument = ownerDocument;
    this.nodeType = nodeType;
    this.tagName = tagName ? tagName.toUpperCase() : null;
    this.children = [];
    this.parentNode = null;
    this.attrs = {};
    this._className = "";
    this._text = text;
    this._hidden = false;
    this._disabled = false;
    this._inert = false;
    this.value = "";
    this.open = false;
    this.scrollTop = 0;
    this.scrollHeight = 100;
    this.clientHeight = 100;
    this.listeners = new Map();
    this.classList = creerClassList(this);
    const self = this;
    this.dataset = new Proxy(
      {},
      {
        get(_target, prop) {
          if (typeof prop !== "string") return undefined;
          const attr = "data-" + kebabCase(prop);
          return self.attrs[attr];
        },
        set(_target, prop, val) {
          if (typeof prop === "string") {
            self.attrs["data-" + kebabCase(prop)] = String(val);
          }
          return true;
        },
        deleteProperty(_target, prop) {
          if (typeof prop === "string") {
            delete self.attrs["data-" + kebabCase(prop)];
          }
          return true;
        },
      }
    );
  }

  get id() {
    return this.attrs.id || "";
  }
  set id(v) {
    this.attrs.id = String(v);
  }

  get content() {
    return this.attrs.content || "";
  }
  set content(v) {
    this.attrs.content = String(v);
  }

  get className() {
    return this._className;
  }
  set className(v) {
    this.setAttribute("class", String(v || ""));
  }

  get hidden() {
    return this._hidden;
  }
  set hidden(v) {
    this._hidden = Boolean(v);
    if (this._hidden) this.attrs.hidden = "";
    else delete this.attrs.hidden;
  }

  get disabled() {
    return this._disabled;
  }
  set disabled(v) {
    this._disabled = Boolean(v);
    if (this._disabled) this.attrs.disabled = "";
    else delete this.attrs.disabled;
  }

  get inert() {
    return this._inert;
  }
  set inert(v) {
    this._inert = Boolean(v);
    if (this._inert) this.attrs.inert = "";
    else delete this.attrs.inert;
  }

  get textContent() {
    if (this.nodeType === 3) return this._text;
    return this.children.map((c) => c.textContent).join("");
  }
  set textContent(v) {
    this._text = String(v === null || v === undefined ? "" : v);
    if (this.nodeType === 1) {
      for (const c of this.children) c.parentNode = null;
      this.children = this._text ? [new FakeNode(this.ownerDocument, 3, null, this._text)] : [];
      for (const c of this.children) c.parentNode = this;
    }
  }

  setAttribute(k, v) {
    const val = String(v);
    this.attrs[k] = val;
    if (k === "class") this._className = val;
    else if (k === "hidden") this._hidden = true;
    else if (k === "disabled") this._disabled = true;
    else if (k === "inert") this._inert = true;
  }

  getAttribute(k) {
    if (k === "class") return this._className || null;
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }

  hasAttribute(k) {
    return Object.prototype.hasOwnProperty.call(this.attrs, k);
  }

  removeAttribute(k) {
    delete this.attrs[k];
    if (k === "hidden") this._hidden = false;
    else if (k === "disabled") this._disabled = false;
    else if (k === "inert") this._inert = false;
  }

  appendChild(child) {
    if (child.nodeType === 11) {
      const items = [...child.children];
      child.children = [];
      for (const c of items) this.appendChild(c);
      return child;
    }
    if (child.parentNode) child.remove();
    child.parentNode = this;
    this.children.push(child);
    return child;
  }

  append(...items) {
    for (const item of items) {
      if (item === null || item === undefined) continue;
      if (typeof item === "string" || typeof item === "number") {
        this.appendChild(new FakeNode(this.ownerDocument, 3, null, String(item)));
      } else {
        this.appendChild(item);
      }
    }
  }

  replaceChildren(...items) {
    for (const c of this.children) c.parentNode = null;
    this.children = [];
    this.append(...items);
  }

  replaceWith(nouveau) {
    if (!this.parentNode) return;
    const idx = this.parentNode.children.indexOf(this);
    if (idx >= 0) {
      nouveau.parentNode = this.parentNode;
      this.parentNode.children.splice(idx, 1, nouveau);
      this.parentNode = null;
    }
  }

  after(nouveau) {
    if (!this.parentNode) return;
    const idx = this.parentNode.children.indexOf(this);
    if (idx >= 0) {
      nouveau.parentNode = this.parentNode;
      this.parentNode.children.splice(idx + 1, 0, nouveau);
    }
  }

  remove() {
    if (!this.parentNode) return;
    const idx = this.parentNode.children.indexOf(this);
    if (idx >= 0) this.parentNode.children.splice(idx, 1);
    this.parentNode = null;
  }

  contains(other) {
    let cur = other;
    while (cur) {
      if (cur === this) return true;
      cur = cur.parentNode;
    }
    return false;
  }

  closest(sel) {
    let cur = this;
    while (cur && cur.nodeType === 1) {
      if (matcherSelecteur(cur, sel)) return cur;
      cur = cur.parentNode;
    }
    return null;
  }

  querySelectorAll(sel) {
    const out = [];
    function marcher(node) {
      for (const c of node.children) {
        if (c.nodeType === 1) {
          if (matcherSelecteur(c, sel)) out.push(c);
          marcher(c);
        }
      }
    }
    marcher(this);
    return out;
  }

  querySelector(sel) {
    return this.querySelectorAll(sel)[0] || null;
  }

  addEventListener(ev, fn) {
    if (!this.listeners.has(ev)) this.listeners.set(ev, []);
    this.listeners.get(ev).push(fn);
  }

  dispatchEvent(event) {
    const evt = {
      type: event.type,
      target: event.target || this,
      currentTarget: this,
      defaultPrevented: false,
      bubbles: event.bubbles !== undefined ? event.bubbles : true,
      isTrusted: event.isTrusted !== undefined ? event.isTrusted : true,
      preventDefault() {
        this.defaultPrevented = true;
      },
      stopPropagation() {
        this._stopped = true;
      },
      ...event,
    };
    let cur = this;
    while (cur) {
      evt.currentTarget = cur;
      const fns = cur.listeners && cur.listeners.get(evt.type);
      if (fns) {
        for (const fn of [...fns]) fn(evt);
      }
      if (!evt.bubbles || evt._stopped) break;
      cur = cur.parentNode || (cur === this.ownerDocument.body ? this.ownerDocument : null);
    }
    return !evt.defaultPrevented;
  }

  click() {
    if (this.disabled) return;
    this.dispatchEvent({ type: "click", bubbles: true, isTrusted: true });
  }

  focus() {
    if (this.disabled) return;
    this.ownerDocument.activeElement = this;
  }

  showModal() {
    this.open = true;
  }

  close() {
    if (!this.open) return;
    this.open = false;
    this.dispatchEvent({ type: "close", bubbles: false });
  }

  scrollIntoView() {}

  getBoundingClientRect() {
    return { width: 1200, height: 700, left: 0, top: 0, right: 1200, bottom: 700 };
  }
}

function creerHarnais({
  largeur = 1280,
  sessionInitiale = null,
  assistantDisponible = true,
  fetchHandler = null,
} = {}) {
  const store = new Map();
  if (sessionInitiale !== null) {
    store.set(
      "trone.assistant.session",
      typeof sessionInitiale === "string" ? sessionInitiale : JSON.stringify(sessionInitiale)
    );
  }

  const sessionStorage = {
    getItem(k) {
      return store.has(k) ? store.get(k) : null;
    },
    setItem(k, v) {
      store.set(String(k), String(v));
    },
    removeItem(k) {
      store.delete(String(k));
    },
    clear() {
      store.clear();
    },
    _brut() {
      return Object.fromEntries(store.entries());
    },
  };

  let maintenantMs = 0;
  let nextTimerId = 1;
  const timers = new Map();

  function fakeSetTimeout(fn, delay = 0) {
    const id = nextTimerId++;
    timers.set(id, { id, fn, at: maintenantMs + Math.max(0, Number(delay) || 0), interval: null });
    return id;
  }
  function fakeClearTimeout(id) {
    timers.delete(id);
  }
  function fakeSetInterval(fn, delay = 0) {
    const id = nextTimerId++;
    const step = Math.max(1, Number(delay) || 1);
    timers.set(id, { id, fn, at: maintenantMs + step, interval: step });
    return id;
  }
  function fakeClearInterval(id) {
    timers.delete(id);
  }

  async function viderMicrotaches(tours = 32) {
    for (let i = 0; i < tours; i += 1) {
      await Promise.resolve();
    }
  }

  async function avancerTemps(ms) {
    const cible = maintenantMs + ms;
    while (true) {
      let prochain = null;
      for (const t of timers.values()) {
        if (t.at <= cible && (!prochain || t.at < prochain.at)) {
          prochain = t;
        }
      }
      if (!prochain) break;
      maintenantMs = prochain.at;
      if (prochain.interval !== null) {
        prochain.at = maintenantMs + prochain.interval;
      } else {
        timers.delete(prochain.id);
      }
      prochain.fn();
      await viderMicrotaches();
    }
    maintenantMs = cible;
    await viderMicrotaches();
  }

  const doc = {
    nodeType: 9,
    hidden: false,
    activeElement: null,
    listeners: new Map(),
    adoptedStyleSheets: [],
    createElement(tag) {
      return new FakeNode(doc, 1, tag);
    },
    createElementNS(_ns, tag) {
      return new FakeNode(doc, 1, tag);
    },
    createTextNode(t) {
      return new FakeNode(doc, 3, null, String(t));
    },
    createDocumentFragment() {
      return new FakeNode(doc, 11);
    },
    addEventListener(ev, fn) {
      if (!this.listeners.has(ev)) this.listeners.set(ev, []);
      this.listeners.get(ev).push(fn);
    },
    dispatchEvent(event) {
      const fns = this.listeners.get(event.type) || [];
      const evt = {
        defaultPrevented: false,
        preventDefault() {
          this.defaultPrevented = true;
        },
        ...event,
      };
      for (const fn of [...fns]) fn(evt);
      return !evt.defaultPrevented;
    },
    contains(el) {
      return doc.body.contains(el) || doc.head.contains(el);
    },
    querySelector(sel) {
      return doc.head.querySelector(sel) || doc.body.querySelector(sel);
    },
    querySelectorAll(sel) {
      return [...doc.head.querySelectorAll(sel), ...doc.body.querySelectorAll(sel)];
    },
    getElementById(id) {
      return doc.querySelector(`#${id}`);
    },
  };

  doc.head = new FakeNode(doc, 1, "head");
  doc.body = new FakeNode(doc, 1, "body");
  doc.activeElement = doc.body;

  function el(tag, attrs = {}, ...children) {
    const node = doc.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "hidden") node.hidden = Boolean(v);
      else if (k === "disabled") node.disabled = Boolean(v);
      else node.setAttribute(k, v);
    }
    node.append(...children);
    return node;
  }

  doc.head.append(el("meta", { name: "trone-csrf", content: "csrf-test-token" }));

  const cadre = el(
    "div",
    { class: "cadre" },
    el(
      "header",
      { class: "haut" },
      el("div", {}, el("span", { id: "horloge" }, "jeudi 24 décembre, 15:00")),
      el(
        "div",
        { class: "groupe" },
        el("span", { id: "livre" }, "Livre 0"),
        el("button", { id: "btn-notifications", type: "button" }, "Activer les notifications"),
        el("button", { id: "ouvrir-palette", type: "button" }, "⌘K")
      )
    ),
    el(
      "main",
      { class: "scene", id: "scene" },
      el("svg", { class: "anneau", id: "anneau" }),
      el(
        "section",
        { class: "centre", id: "centre" },
        el("p", { class: "phrase", id: "phrase" }),
        el("ul", { class: "apercu", id: "apercu", hidden: true }),
        el("p", { class: "ensuite", id: "ensuite" }),
        el("p", { class: "avertissements-ligne", id: "avertissements", hidden: true }),
        el(
          "p",
          { class: "centre-assistant" },
          el(
            "button",
            {
              type: "button",
              class: "lien-assistant",
              id: "ouvrir-assistant-centre",
              "aria-controls": "panneau-assistant",
              "aria-expanded": "false",
            },
            "Demander à l'assistant"
          )
        )
      ),
      el(
        "nav",
        { class: "stations", id: "stations" },
        el(
          "div",
          { class: "station", "data-id": "atelier", "data-etat": "pret" },
          el("button", { type: "button" }, "Atelier")
        )
      )
    ),
    el("footer", { class: "rail" }, el("ol", { id: "rail" }))
  );

  const palette = el(
    "dialog",
    { class: "palette", id: "palette" },
    el("input", { id: "recherche" }),
    el("ul", { id: "resultats" }),
    el("div", { class: "feuille", id: "feuille", hidden: true }),
    el("div", { class: "palette-panneau", id: "palette-panneau", hidden: true })
  );

  const panneauAssistant = el(
    "aside",
    {
      class: "panneau-assistant",
      id: "panneau-assistant",
      role: "complementary",
      "aria-label": "Assistant de la Forge",
      "data-assistant-disponible": assistantDisponible ? "true" : "false",
      "hx-disable": "",
      hidden: true,
    },
    el(
      "header",
      { class: "assistant-tete" },
      el("div", { class: "assistant-tete-titre" }, el("h2", { id: "assistant-titre" }, "Assistant")),
      el(
        "div",
        { class: "assistant-tete-actions" },
        el("button", { type: "button", id: "assistant-btn-historique", "aria-expanded": "false" }, "Historique"),
        el("button", { type: "button", id: "assistant-btn-nouveau" }, "Nouveau"),
        el("button", { type: "button", id: "assistant-fermer" }, "Fermer")
      )
    ),
    el(
      "section",
      { class: "assistant-historique", id: "assistant-historique", hidden: true },
      el("ul", { class: "assistant-liste-conversations", id: "assistant-liste-conversations" })
    ),
    el(
      "div",
      { class: "assistant-indisponible", id: "assistant-indisponible", hidden: assistantDisponible },
      el("p", {}, "L'assistant n'est pas disponible sur ce poste.")
    ),
    el(
      "div",
      { class: "assistant-fil", id: "assistant-fil" },
      el(
        "div",
        { class: "assistant-vide", id: "assistant-vide" },
        el(
          "div",
          { class: "assistant-exemples" },
          el("button", { type: "button", class: "assistant-exemple", "data-exemple": "Exemple 1" }, "Exemple 1"),
          el("button", { type: "button", class: "assistant-exemple", "data-exemple": "Exemple 2" }, "Exemple 2")
        )
      ),
      el("div", { class: "assistant-messages", id: "assistant-messages" }),
      el("section", { class: "assistant-commandes-liees", id: "assistant-commandes-liees", hidden: true })
    ),
    el(
      "form",
      { class: "assistant-saisie-zone", id: "assistant-formulaire" },
      el(
        "div",
        { class: "assistant-tour-barre", id: "assistant-tour-barre", hidden: true },
        el("span", { class: "assistant-tour-statut", id: "assistant-tour-statut" }, "L'assistant réfléchit…"),
        el("button", { type: "button", id: "assistant-arreter" }, "Arrêter")
      ),
      el("textarea", { id: "assistant-saisie", disabled: !assistantDisponible }),
      el(
        "div",
        { class: "assistant-saisie-actions" },
        el("button", { type: "submit", id: "assistant-envoyer", disabled: !assistantDisponible }, "Envoyer")
      )
    )
  );

  doc.body.append(
    cadre,
    palette,
    panneauAssistant,
    el("div", { class: "avis", id: "avis" }),
    el("div", { id: "bandeau-touch-id", hidden: true }, el("span", {}, "")),
    el("p", { id: "indice-fort", hidden: true })
  );

  const windowListeners = new Map();
  const win = {
    innerWidth: largeur,
    innerHeight: 800,
    sessionStorage,
    matchMedia: () => ({ matches: false }),
    confirm: () => true,
    addEventListener(ev, fn) {
      if (!windowListeners.has(ev)) windowListeners.set(ev, []);
      windowListeners.get(ev).push(fn);
    },
    dispatchEvent(event) {
      const fns = windowListeners.get(event.type) || [];
      for (const fn of [...fns]) fn(event);
    },
    requestAnimationFrame(fn) {
      fn();
      return 1;
    },
  };

  const requetes = [];
  async function fakeFetch(url, opts = {}) {
    const entree = {
      url: String(url),
      method: (opts && opts.method) || "GET",
      body: opts && opts.body ? JSON.parse(opts.body) : null,
      signal: opts && opts.signal ? opts.signal : null,
    };
    requetes.push(entree);

    if (typeof fetchHandler === "function") {
      const rep = await fetchHandler(entree);
      if (rep !== undefined) {
        const status = rep.status || 200;
        const ok = status >= 200 && status < 300;
        return {
          ok,
          status,
          async json() {
            return rep.json !== undefined ? rep.json : rep;
          },
        };
      }
    }

    if (entree.url === "/api/visite") {
      return { ok: true, status: 200, async json() { return { ok: true }; } };
    }
    if (entree.url === "/api/vue") {
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            horloge: "jeudi 24 décembre, 15:00",
            livre: "Livre 0",
            assistant_disponible: assistantDisponible,
            atelier_disponible: true,
            ordre_stations: ["atelier"],
            stations: {
              atelier: {
                id: "atelier",
                nom: "Atelier",
                role: "Commandes",
                etat: "pret",
                ligne: "prêt",
                items: [],
              },
            },
            flux: [],
            arbitre: { segments: [], ensuite: "" },
            rail: [],
            approbations_ids: [],
          };
        },
      };
    }
    return { ok: true, status: 200, async json() { return {}; } };
  }

  class FakeAbortController {
    constructor() {
      this.signal = { aborted: false };
    }
    abort() {
      this.signal.aborted = true;
    }
  }

  const sandbox = {
    window: win,
    document: doc,
    navigator: {},
    fetch: fakeFetch,
    AbortController: FakeAbortController,
    setTimeout: fakeSetTimeout,
    clearTimeout: fakeClearTimeout,
    setInterval: fakeSetInterval,
    clearInterval: fakeClearInterval,
    requestAnimationFrame: win.requestAnimationFrame,
    encodeURIComponent,
    decodeURIComponent,
    console,
    Date,
    Math,
    JSON,
    Set,
    Map,
    Array,
    Object,
    String,
    Number,
    Boolean,
    RegExp,
    Error,
    Promise,
  };
  sandbox.globalThis = sandbox;
  sandbox.self = sandbox;

  const code = fs.readFileSync(APP_JS_PATH, "utf-8");
  vm.runInNewContext(code, sandbox, { filename: APP_JS_PATH });

  return {
    window: win,
    document: doc,
    sessionStorage,
    requetes,
    avancerTemps,
    viderMicrotaches,
    timers,
  };
}

module.exports = { creerHarnais };
