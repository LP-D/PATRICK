// static/reglages.js : la tâche de publication horaire a trois états. Windows muet (`registered: null`) n'est pas « inactive », et enregistrer le
// dossier dans cet état ne demande ni création ni suppression de la tâche.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { page, settle, server } = require("./dom.js");
const RENDERED = fs.readFileSync(process.argv[2], "utf8");
// Le serveur n'écrit la case que sous Windows : ajoutée ailleurs (CI sous Linux).
const HTML = RENDERED.includes('id="share-schedule"') ? RENDERED
    : RENDERED.replace('<p id="share-note"', '<input type="checkbox" id="share-schedule"><p id="share-task"></p><p id="share-note"');
const TEXTS = { app_task_on: "active ({next})", app_task_off: "inactive", app_task_unknown: "inconnue" };

async function open(registered) {
    const overview = { share: { folder: "", task: { registered, next_run: "demain" } }, prefs: {}, version: {}, update: {}, paths: {}, backups: {}, last_launch: null };
    const net = server({ "/api/app/overview": overview, "/api/app/share/suggestions": {}, "/api/app/share/apply": { warnings: [] }, "/api/": {}, "/fragments/": "" });
    const p = page(HTML, { pathname: "/reglages", globals: { fetch: net.fetch, I18N: TEXTS } });
    p.run("plural.js", "reglages.js");
    await settle();
    return { ...p, net };
}

(async () => {
    for (const [registered, text, sent] of [[true, "active (demain)", true], [false, "inactive", false], [null, "inconnue", null]]) {
        const p = await open(registered);
        assert.equal(p.$("share-task").textContent, text);
        assert.equal(!!p.$("share-schedule").indeterminate, registered === null);
        p.$("share-save").click();
        await settle();
        assert.equal(p.net.to("/api/app/share/apply")[0].body.schedule, sent);
    }
    console.log("ok");
})().catch((err) => { console.error(err); process.exit(1); });
