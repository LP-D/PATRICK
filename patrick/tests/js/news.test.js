// Tests de static/news.js : un fragment demandé au clic garde la langue de l'adresse (`?lang=`), comme ceux de lazy.js. Lancé par
// tests/webapp/test_news_page.py, avec un faux document.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const on = {}, asked = [];
globalThis.document = { addEventListener: (k, f) => { (on[k] = on[k] || []).push(f); }, getElementById: () => null, querySelectorAll: () => [], querySelector: () => null, dispatchEvent() {} };
globalThis.window = { I18N: {}, PatrickPlural: (t) => t, location: { search: "?lang=fr" } };
window.PatrickKit = require(path.join(__dirname, "..", "..", "patrick", "webapp", "static", "page_kit.js"));
globalThis.fetch = (url) => { asked.push(url); return Promise.resolve({ ok: true, text: () => Promise.resolve("") }); };
globalThis.CustomEvent = class { };
require(path.join(__dirname, "..", "..", "patrick", "webapp", "static", "news.js"));

const host = {}, button = { disabled: false }, doc = { value: "7" };
const form = { dataset: { newsCompare: "/fragments/news-compare" }, elements: { doc }, doc,
    querySelector: (s) => (/result/.test(s) ? host : (/select|doc/.test(s) ? doc : button)), closest: () => ({ querySelector: () => host }), parentNode: { querySelector: () => host }, nextElementSibling: host };
globalThis.FormData = class { get() { return "7"; } };
on.submit.forEach((f) => f({ target: form, preventDefault() {} }));
assert.deepEqual(asked, ["/fragments/news-compare?doc=7&lang=fr"]);
window.location.search = "";
on.submit.forEach((f) => f({ target: form, preventDefault() {} }));
assert.equal(asked[1], "/fragments/news-compare?doc=7");
