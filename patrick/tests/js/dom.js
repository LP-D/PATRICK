// DOM minimal pour exécuter un vrai script de page sous Node, sans dépendance : analyse HTML simple, sélecteurs composés, évènements qui
// remontent, champs de formulaire, dialogues. Assez pour les scripts testés ici, pas un navigateur : ni mise en page, ni CSS, ni HTML mal formé.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const STATIC = path.join(__dirname, "..", "..", "patrick", "webapp", "static");
const VOID = new Set(["area", "br", "col", "hr", "img", "input", "link", "meta", "source", "wbr"]);
const RAW = new Set(["script", "style", "textarea", "title"]);
const REFLECTED = ["id", "lang", "href", "type", "name", "title", "action", "min", "max", "placeholder", "download"];
const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: '"', nbsp: "\u00a0" };
const decode = (t) => t.replace(/&(#x?[\da-f]+|\w+);/gi, (m, k) => (k[0] === "#" ? String.fromCodePoint(k[1].toLowerCase() === "x" ? parseInt(k.slice(2), 16) : +k.slice(1)) : ENTITIES[k] || m));
const encode = (t) => String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const camel = (k) => k.replace(/-(\w)/g, (_, c) => c.toUpperCase());
const kebab = (k) => k.replace(/[A-Z]/g, (c) => "-" + c.toLowerCase());

class Text {
    constructor(data) { this.data = data; this.parentNode = null; }
    get textContent() { return this.data; }
}

class Event {
    constructor(type, init) { Object.assign(this, { bubbles: false, defaultPrevented: false }, init, { type }); }
    preventDefault() { this.defaultPrevented = true; }
    stopPropagation() { this.stopped = true; }
}

class El {
    constructor(tag, doc) {
        this.tagName = tag.toUpperCase(); this.ownerDocument = doc; this.attrs = {}; this.childNodes = []; this.parentNode = null;
        this.listeners = {};
        this.style = Object.defineProperty({}, "setProperty", { value(k, v) { this[k] = String(v); } });
        this.dataset = new Proxy(this.attrs, {
            get: (a, k) => a["data-" + kebab(String(k))], has: (a, k) => "data-" + kebab(String(k)) in a,
            set: (a, k, v) => { a["data-" + kebab(k)] = String(v); return true; },
        });
        const el = this, names = () => el.className.split(/\s+/).filter(Boolean);
        this.classList = {
            contains: (c) => names().includes(c), add: (c) => { if (!names().includes(c)) el.className = [...names(), c].join(" "); },
            remove: (c) => { el.className = names().filter((x) => x !== c).join(" "); },
            toggle(c, on) { on = on === undefined ? !this.contains(c) : on; if (on) this.add(c); else this.remove(c); return on; },
        };
    }
    // --- attributs
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
    setAttribute(k, v) { this.attrs[k] = String(v); }
    hasAttribute(k) { return k in this.attrs; }
    removeAttribute(k) { delete this.attrs[k]; }
    get className() { return this.attrs.class || ""; }
    set className(v) { this.attrs.class = String(v); }
    get tabIndex() { return Number(this.attrs.tabindex || 0); }
    set tabIndex(v) { this.attrs.tabindex = String(v); }
    // --- arbre
    get children() { return this.childNodes.filter((c) => c instanceof El); }
    get parentElement() { return this.parentNode; }
    get nodeType() { return 1; }
    get firstChild() { return this.childNodes[0] || null; }
    get lastChild() { return this.childNodes.at(-1) || null; }
    get content() { return this; }                                                                     // <template>
    cloneNode() { const copy = new El(this.tagName, this.ownerDocument); Object.assign(copy.attrs, this.attrs); this.childNodes.forEach((c) => copy.append(c instanceof El ? c.cloneNode() : c.data)); return copy; }
    get nextElementSibling() { const s = this.parentNode.children; return s[s.indexOf(this) + 1] || null; }
    get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === this.ownerDocument.documentElement; }
    insertBefore(node, ref) {
        if (!(node instanceof El || node instanceof Text)) throw new TypeError("insertBefore : pas un nœud");      // comme un navigateur
        if (node.parentNode) node.remove ? node.remove() : 0;
        const i = ref ? this.childNodes.indexOf(ref) : this.childNodes.length;
        if (i < 0) throw new Error("insertBefore : repère absent");
        this.childNodes.splice(i, 0, node);
        node.parentNode = this;
        return node;
    }
    appendChild(node) { return this.insertBefore(node, null); }
    append(...nodes) { nodes.forEach((n) => this.appendChild(n instanceof El ? n : new Text(String(n)))); }
    replaceChildren(...nodes) { this.childNodes.forEach((c) => { c.parentNode = null; }); this.childNodes = []; this.append(...nodes); }
    removeChild(node) { this.childNodes.splice(this.childNodes.indexOf(node), 1); node.parentNode = null; return node; }
    remove() { if (this.parentNode) this.parentNode.removeChild(this); }
    get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
    set textContent(t) { this.replaceChildren(...(t === "" ? [] : [t])); }
    get innerHTML() { return this.childNodes.map((c) => (c instanceof El ? c.outerHTML : encode(c.data))).join(""); }
    get outerHTML() { const t = this.tagName.toLowerCase(); return `<${t}${Object.entries(this.attrs).map(([k, v]) => ` ${k}="${encode(v)}"`).join("")}>${VOID.has(t) ? "" : this.innerHTML + `</${t}>`}`; }
    set innerHTML(html) { this.replaceChildren(); parse(html, this, this.ownerDocument); }
    // --- recherche
    *walk() { for (const c of this.children) { yield c; yield* c.walk(); } }
    querySelectorAll(sel) {
        if (sel.startsWith(":scope > ")) return this.children.filter((e) => e.matches(sel.slice(9)));
        return [...this.walk()].filter((e) => e.matches(sel));
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    matches(sel) { return sel.split(",").some((one) => matchChain(this, one.trim().split(/\s+/))); }
    closest(sel) { let e = this; while (e && !e.matches(sel)) e = e.parentNode; return e; }
    // --- tableaux
    get tHead() { return this.children.find((c) => c.tagName === "THEAD") || null; }
    get tBodies() { return this.children.filter((c) => c.tagName === "TBODY"); }
    get rows() { return this.querySelectorAll("tr"); }
    get cells() { return this.children.filter((c) => c.tagName === "TD" || c.tagName === "TH"); }
    // --- formulaires
    get options() { return this.querySelectorAll("option"); }
    get form() { return this.attrs.form ? this.ownerDocument.getElementById(this.attrs.form) : this.closest("form"); }
    get value() {
        if (this._value !== undefined) return this._value;
        if (this.tagName === "SELECT") { const o = this.options.find((x) => x.hasAttribute("selected")) || this.options[0]; return o ? o.value : ""; }
        if (this.tagName === "OPTION" && !("value" in this.attrs)) return this.textContent.trim();
        return this.attrs.value !== undefined ? this.attrs.value : (this.attrs.type === "checkbox" ? "on" : "");
    }
    set value(v) {
        v = String(v);
        if (this.tagName === "SELECT") v = this.options.some((o) => o.value === v) ? v : "";        // comme un navigateur
        if (this.tagName === "OPTION") this.attrs.value = v; else this._value = v;
    }
    get checked() { return this._checked !== undefined ? this._checked : "checked" in this.attrs; }
    set checked(v) { this._checked = !!v; }
    // --- comportement
    addEventListener(type, fn, opts) {                                     // phase de capture : avant les autres, sur ce nœud seulement
        const list = this.listeners[type] = this.listeners[type] || [];
        if (opts === true || (opts && opts.capture)) list.unshift(fn); else list.push(fn);
    }
    dispatchEvent(ev) {
        ev.target = ev.target || this;
        for (let n = this; n; n = n.parentNode || (n === this.ownerDocument.documentElement ? this.ownerDocument : null)) {
            (n.listeners[ev.type] || []).slice().forEach((f) => f.call(n, ev));
            if (!ev.bubbles || ev.stopped) break;
        }
        return !ev.defaultPrevented;
    }
    getBoundingClientRect() { return { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 }; }
    contains(el) { for (let n = el; n; n = n.parentNode) if (n === this) return true; return false; }
    click() {
        if (this.disabled) return;
        if (this.attrs.type === "checkbox") this.checked = !this.checked;
        this.ownerDocument.clicked.push(this);
        this.dispatchEvent(new Event("click", { bubbles: true }));
        if (this.attrs.type === "checkbox") this.dispatchEvent(new Event("change", { bubbles: true }));
    }
    focus() { this.ownerDocument.activeElement = this; }
    select() {}
    scrollIntoView() {}
    showModal() { this.setAttribute("open", ""); }
    close() { this.removeAttribute("open"); }
}
REFLECTED.forEach((k) => Object.defineProperty(El.prototype, k, { get() { return this.attrs[k] || ""; }, set(v) { this.attrs[k] = String(v); } }));
["hidden", "disabled"].forEach((k) => Object.defineProperty(El.prototype, k, { get() { return k in this.attrs; }, set(v) { if (v) this.attrs[k] = ""; else delete this.attrs[k]; } }));

function matchOne(el, part) {
    let rest = part, ok = true;
    const take = (re, test) => { rest = rest.replace(re, (...m) => { ok = ok && test(...m); return ""; }); };
    take(/\[([\w-]+)(?:(\^?)=["']?([^"'\]]*)["']?)?\]/g, (_, k, start, v) => el.hasAttribute(k) && (v === undefined || (start ? el.getAttribute(k).startsWith(v) : el.getAttribute(k) === v)));
    take(/:checked/g, () => el.checked);
    take(/:last-of-type/g, () => el.parentNode.children.filter((c) => c.tagName === el.tagName).at(-1) === el);
    take(/#([\w-]+)/g, (_, id) => el.id === id);
    take(/\.([\w-]+)/g, (_, c) => el.classList.contains(c));
    take(/^(\*|[a-z][\w]*)/i, (_, t) => t === "*" || el.tagName === t.toUpperCase());
    if (rest) throw new Error("sélecteur non géré par dom.js : " + part);
    return ok;
}
function matchChain(el, parts) {
    if (!matchOne(el, parts.at(-1))) return false;
    if (parts.length === 1) return true;
    for (let p = el.parentNode; p; p = p.parentNode) if (matchChain(p, parts.slice(0, -1))) return true;
    return false;
}

function parse(html, root, doc) {
    let at = root;
    const token = /<!--[\s\S]*?-->|<!doctype[^>]*>|<\/([\w-]+)\s*>|<([\w-]+)((?:\s+[^\s=>/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?|\s+|\/)*)>|[^<]+|</gi;
    for (let m; (m = token.exec(html));) {
        const [text, close, open, attrs] = m;
        if (close) {
            let e = at;
            while (e !== root && e.tagName !== close.toUpperCase()) e = e.parentNode;
            if (e !== root) at = e.parentNode;
        } else if (open) {
            const el = new El(open, doc), tag = open.toLowerCase();
            for (const a of (attrs || "").matchAll(/([^\s=/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) el.attrs[a[1].toLowerCase()] = decode(a[2] ?? a[3] ?? a[4] ?? "");
            at.appendChild(el);
            if (RAW.has(tag)) {
                const end = html.toLowerCase().indexOf("</" + tag, token.lastIndex);
                if (end > token.lastIndex) el.append(tag === "script" ? html.slice(token.lastIndex, end) : decode(html.slice(token.lastIndex, end)));
                token.lastIndex = html.indexOf(">", end) + 1;
            } else if (!VOID.has(tag)) at = el;
        } else if (!/^<!/.test(text)) at.append(decode(text));
    }
}

/** Une page prête à recevoir des scripts : `html` = le corps (ou une page entière), `globals` = ce que `window` doit offrir en plus. */
function page(html, { lang = "fr", search = "", hash = "", pathname = "/page", globals = {} } = {}) {
    const doc = { listeners: {}, cookie: "", hidden: false, readyState: "complete", clicked: [], activeElement: null, title: "Page d'essai" };
    const root = doc.documentElement = new El("html", doc);
    root.lang = lang;
    parse(html, root, doc);
    doc.body = root.querySelector("body") || root;
    Object.assign(doc, {
        createElement: (t) => new El(t, doc), createElementNS: (_n, t) => new El(t, doc), createTextNode: (t) => new Text(t),
        getElementById: (id) => [...root.walk()].find((e) => e.id === id) || null,
        querySelector: (s) => root.querySelector(s), querySelectorAll: (s) => root.querySelectorAll(s),
        addEventListener: El.prototype.addEventListener,
        removeEventListener(type, fn) { this.listeners[type] = (this.listeners[type] || []).filter((f) => f !== fn); },
        dispatchEvent(ev) { ev.target = ev.target || doc; (doc.listeners[ev.type] || []).forEach((f) => f(ev)); },
    });
    const listeners = {}, storage = (store) => ({ getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) });
    const window = {
        document: doc, console, URLSearchParams, Blob, Event, CustomEvent: Event, location: { pathname, search, hash, href: "http://localhost" + pathname + search + hash, reload() { window.reloaded = (window.reloaded || 0) + 1; } },
        localStorage: storage(new Map()), sessionStorage: storage(new Map()), navigator: {}, innerWidth: 1000, innerHeight: 800,
        requestAnimationFrame: (fn) => { fn(); return 0; },
        history: { replaceState: (_s, _t, url) => { window.location.hash = url; } },
        URL: { createObjectURL: (blob) => { window.blobs.push(blob); return "blob:1"; }, revokeObjectURL() {} }, blobs: [],
        setTimeout: (fn, ms) => { if (!(ms >= 10000)) fn(); return 0; }, clearTimeout() {}, AbortController,      // au-delà de 10 s (garde, suivi) : jamais
        addEventListener: (t, f) => { (listeners[t] = listeners[t] || []).push(f); }, fire: (t) => (listeners[t] || []).forEach((f) => f({})),
        dispatchEvent: (ev) => (listeners[ev.type] || []).forEach((f) => f(ev)),
        ...globals,
    };
    window.window = window;
    vm.createContext(window);
    return {
        window, document: doc, $: (id) => doc.getElementById(id),
        run: (...files) => files.forEach((f) => vm.runInContext(fs.readFileSync(path.join(STATIC, f), "utf8"), window, { filename: f })),
        key: (el, key) => { const ev = new Event("keydown", { bubbles: true, key }); el.dispatchEvent(ev); return ev; },
        set(el, value, type = "change") { el.value = value; el.dispatchEvent(new Event(type, { bubbles: true })); },
    };
}

/** Horloge à la main : à passer dans `globals` d'une page. `await clock.advance(ms)` lance ce qui échoit, dans l'ordre. */
function clock(start = 0) {
    let now = start, seq = 0, jobs = [];
    const add = (fn, ms, every) => { jobs.push({ id: ++seq, at: now + (ms || 0), fn, every }); return seq; }, drop = (id) => { jobs = jobs.filter((j) => j.id !== id); };
    class FakeDate extends Date { constructor(...a) { if (a.length) super(...a); else super(now); } static now() { return now; } }
    return {
        globals: { setTimeout: (f, ms) => add(f, ms), setInterval: (f, ms) => add(f, ms, ms), clearTimeout: drop, clearInterval: drop, Date: FakeDate },
        get waiting() { return jobs.length; },
        async advance(ms) {
            const end = now + ms;
            for (let next; (next = jobs.filter((j) => j.at <= end).sort((a, b) => a.at - b.at || a.id - b.id)[0]);) {
                now = next.at;
                if (next.every) next.at += next.every; else drop(next.id);
                next.fn();
                await settle();
            }
            now = end;
            await settle();
        },
    };
}

/** Serveur simulé : `routes` = { début d'adresse: réponse, ou fonction(url, options) -> réponse }. `Error` = panne ; nombre = code HTTP en erreur ; texte = HTML. */
function server(routes) {
    const calls = [];
    const fetch = async (url, opts = {}) => {
        calls.push({ url, method: opts.method || "GET", body: opts.body && JSON.parse(opts.body) });
        const key = Object.keys(routes).filter((k) => url.startsWith(k)).sort((a, b) => b.length - a.length)[0];
        if (key === undefined) throw new Error("adresse non simulée : " + url);
        let data = routes[key];
        if (typeof data === "function") data = await data(url, opts);
        if (data instanceof Error) throw data;
        const status = typeof data === "number" ? data : (data && data.httpStatus) || 200;
        return { ok: status < 400, status, json: async () => data, text: async () => String(data) };
    };
    return { calls, routes, fetch, to: (start) => calls.filter((c) => c.url.startsWith(start)) };
}

const settle = async () => { for (let i = 0; i < 40; i++) await Promise.resolve(); };
module.exports = { page, settle, Event, clock, server };
