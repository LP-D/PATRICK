// DOM minimal pour exécuter un vrai script de page sous Node, sans dépendance : analyse HTML simple, sélecteurs composés, évènements qui
// remontent, champs de formulaire, dialogues. Assez pour les scripts testés ici, pas un navigateur : ni mise en page, ni CSS, ni HTML mal formé.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const STATIC = path.join(__dirname, "..", "..", "patrick", "webapp", "static");
const VOID = new Set(["area", "br", "col", "hr", "img", "input", "link", "meta", "source", "wbr"]);
const RAW = new Set(["script", "style", "textarea", "title"]);
const REFLECTED = ["id", "href", "type", "name", "title", "action", "min", "max", "placeholder", "download"];
const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: '"', nbsp: "\u00a0" };
const decode = (t) => t.replace(/&(#x?[\da-f]+|\w+);/gi, (m, k) => (k[0] === "#" ? String.fromCodePoint(k[1].toLowerCase() === "x" ? parseInt(k.slice(2), 16) : +k.slice(1)) : ENTITIES[k] || m));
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
        this.listeners = {}; this.style = {};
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
    get nextElementSibling() { const s = this.parentNode.children; return s[s.indexOf(this) + 1] || null; }
    get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === this.ownerDocument.documentElement; }
    insertBefore(node, ref) {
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
    set innerHTML(html) { this.replaceChildren(); parse(html, this, this.ownerDocument); }
    // --- recherche
    *walk() { for (const c of this.children) { yield c; yield* c.walk(); } }
    querySelectorAll(sel) { return [...this.walk()].filter((e) => e.matches(sel)); }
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
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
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
    take(/\[([\w-]+)(?:=["']?([^"'\]]*)["']?)?\]/g, (_, k, v) => el.hasAttribute(k) && (v === undefined || el.getAttribute(k) === v));
    take(/:checked/g, () => el.checked);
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
function page(html, { lang = "fr", search = "", hash = "", globals = {} } = {}) {
    const doc = { listeners: {}, readyState: "complete", clicked: [], activeElement: null, title: "Page d'essai" };
    const root = doc.documentElement = new El("html", doc);
    root.lang = lang;
    parse(html, root, doc);
    doc.body = root.querySelector("body") || root;
    Object.assign(doc, {
        createElement: (t) => new El(t, doc), createElementNS: (_n, t) => new El(t, doc), createTextNode: (t) => new Text(t),
        getElementById: (id) => [...root.walk()].find((e) => e.id === id) || null,
        querySelector: (s) => root.querySelector(s), querySelectorAll: (s) => root.querySelectorAll(s),
        addEventListener: El.prototype.addEventListener,
        dispatchEvent(ev) { ev.target = ev.target || doc; (doc.listeners[ev.type] || []).forEach((f) => f(ev)); },
    });
    const store = new Map(), listeners = {};
    const window = {
        document: doc, console, URLSearchParams, Blob, Event, CustomEvent: Event, location: { search, hash, href: "http://localhost/page" + search + hash },
        localStorage: { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)) },
        history: { replaceState: (_s, _t, url) => { window.location.hash = url; } },
        URL: { createObjectURL: (blob) => { window.blobs.push(blob); return "blob:1"; }, revokeObjectURL() {} }, blobs: [],
        setTimeout: (fn) => { fn(); return 0; }, clearTimeout() {},
        addEventListener: (t, f) => { (listeners[t] = listeners[t] || []).push(f); }, fire: (t) => (listeners[t] || []).forEach((f) => f({})),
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

const settle = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };
module.exports = { page, settle, Event };
