/* Lecture d'un cours : le plan suit la section lue, les sections dépassées sont cochées et comptées, et la page propose de reprendre au dernier
   paragraphe lu (AF43). Tout reste dans ce navigateur (`localStorage`, une entrée par cours) : rien n'est envoyé au serveur. Sans stockage ou sans
   JavaScript, le plan reste un simple sommaire à liens. */
(function () {
    "use strict";
    var LINE = 90;                 // ligne de lecture, en pixels sous le haut de la fenêtre (sous la barre du haut)
    var JUMP = 1.5;                // au-delà de 1,5 hauteur de fenêtre d'un coup, c'est un saut : rien n'est compté comme lu

    // ---- fonctions pures (testées sous Node)
    /** Sections lues en passant de `from` à `to` : celles dépassées par un défilement continu, aucune après un saut ou une remontée. */
    function passed(from, to, delta, viewport) {
        var out = [];
        if (from < 0 || to <= from || delta > JUMP * viewport) return out;
        for (var i = from; i < to; i += 1) out.push(i);
        return out;
    }
    /** Dernier bloc dont le haut a dépassé la ligne de lecture : titre qui le précède et rang depuis ce titre. */
    function locate(blocks, line) {
        var last = -1, head = -1;
        for (var i = 0; i < blocks.length && blocks[i].top <= line; i += 1) { last = i; if (blocks[i].id) head = i; }
        return head < 0 ? null : { id: blocks[head].id, offset: last - head, index: last };
    }
    /** Indice du bloc mémorisé ; borné à sa section si elle a raccourci, −1 si son titre n'existe plus. */
    function find(ids, pos) {
        var head = pos && pos.id ? ids.indexOf(pos.id) : -1;
        if (head < 0) return -1;
        var end = head + 1;
        while (end < ids.length && !ids[end]) end += 1;
        return Math.min(head + Math.max(0, pos.offset | 0), end - 1);
    }
    /** Tant qu'une reprise est proposée, relire quelques lignes plus haut ne l'efface pas. */
    function keepsOffer(offered, current) { return offered >= 0 && current < offered; }
    window.PatrickCourse = { passed: passed, locate: locate, find: find, keepsOffer: keepsOffer };

    // ---- page
    var links = Array.prototype.slice.call(document.querySelectorAll("[data-toc]"));
    var body = document.getElementById("kb-course-body");
    if (!links.length || !body) return;
    var key = "patrick-course-" + (body.dataset.course || "");
    var sections = links.map(function (a) { return { link: a, head: document.getElementById(a.dataset.toc) }; }).filter(function (s) { return s.head; });
    var blocks = Array.prototype.slice.call(body.children);
    var ids = blocks.map(function (b) { return /^H[1-6]$/.test(b.tagName) ? b.id : ""; });
    var state = { pos: null, read: [] };
    try { state = Object.assign(state, JSON.parse(localStorage.getItem(key) || "{}")); } catch (e) { /* stockage indisponible : progression non mémorisée */ }
    if (!Array.isArray(state.read)) state.read = [];
    var current = -1, lastY = window.scrollY, offered = -1;
    var count = document.getElementById("kb-read-count"), bar = document.getElementById("kb-read-bar");
    var resume = document.getElementById("kb-resume"), restart = document.getElementById("kb-restart"), offer = document.getElementById("kb-resume-box");

    function save() { try { localStorage.setItem(key, JSON.stringify(state)); } catch (e) { /* idem */ } }
    function showProgress() {
        var n = 0;
        sections.forEach(function (s) {
            var done = state.read.indexOf(s.head.id) !== -1;
            s.link.classList.toggle("is-read", done);
            var mark = s.link.querySelector(".visually-hidden");
            if (done && !mark) {
                mark = document.createElement("span");
                mark.className = "visually-hidden";
                mark.textContent = " (" + (count ? count.dataset.read : "") + ")";
                s.link.appendChild(mark);
            } else if (!done && mark) mark.remove();
            if (done) n += 1;
        });
        if (count) { count.textContent = count.dataset.template.replace("{n}", n).replace("{total}", sections.length); count.hidden = false; }
        if (bar) { bar.max = sections.length; bar.value = n; bar.hidden = false; }
        if (restart) restart.hidden = n === 0 && offered < 0;
    }
    function setCurrent(i) {
        if (i === current) return;
        if (sections[current]) { sections[current].link.classList.remove("is-current"); sections[current].link.removeAttribute("aria-current"); }
        current = i;
        if (!sections[i]) return;
        var link = sections[i].link, box = link.closest(".kb-toc");
        link.classList.add("is-current");
        link.setAttribute("aria-current", "location");
        if (box && box.scrollHeight > box.clientHeight) {          // plan défilant (grand écran) : garder la section visible sans bouger la page
            var r = link.getBoundingClientRect(), b = box.getBoundingClientRect();
            if (r.top < b.top + 40 || r.bottom > b.bottom - 40) box.scrollTop += r.top - b.top - box.clientHeight / 2;
        }
    }
    function sectionAtLine() {
        var found = -1;
        for (var i = 0; i < sections.length && sections[i].head.getBoundingClientRect().top <= LINE; i += 1) found = i;
        return found;
    }
    function update(moved) {
        var y = window.scrollY, before = current, now = sectionAtLine();
        var done = passed(before, now, y - lastY, window.innerHeight);
        var atEnd = body.getBoundingClientRect().bottom <= window.innerHeight + 2;
        if (atEnd && y > lastY && y - lastY <= JUMP * window.innerHeight) for (var i = Math.max(now, 0); i < sections.length; i += 1) done.push(i);
        lastY = y;
        setCurrent(now);
        if (!moved) return;
        done.forEach(function (i) { if (state.read.indexOf(sections[i].head.id) === -1) state.read.push(sections[i].head.id); });
        var pos = locate(blocks.map(function (b, i) { return { id: ids[i], top: b.getBoundingClientRect().top }; }), LINE);
        if (pos && !keepsOffer(offered, pos.index)) {
            state.pos = { id: pos.id, offset: pos.offset };
            if (offered >= 0) { offered = -1; if (offer) offer.hidden = true; }
        }
        if (done.length) showProgress();
        save();
    }
    var waiting = null;
    window.addEventListener("scroll", function () {
        if (waiting) return;
        waiting = setTimeout(function () { waiting = null; update(true); }, 150);
    }, { passive: true });

    var target = find(ids, state.pos);
    if (target > 1 && !window.location.hash && resume && offer) {          // au tout début du cours, rien à reprendre
        offered = target;
        var title = blocks[ids.indexOf(state.pos.id)].cloneNode(true);
        title.querySelectorAll(".anchor").forEach(function (a) { a.remove(); });
        resume.textContent = resume.dataset.template.replace("{section}", title.textContent.trim());
        offer.hidden = false;
        resume.addEventListener("click", function () {
            var block = blocks[target];
            offered = -1;
            offer.hidden = true;
            window.scrollTo(0, window.scrollY + block.getBoundingClientRect().top - LINE + 10);
            lastY = window.scrollY;
            block.setAttribute("tabindex", "-1");
            block.focus({ preventScroll: true });
        });
    }
    if (restart) restart.addEventListener("click", function () {
        state = { pos: null, read: [] };
        offered = -1;
        if (offer) offer.hidden = true;
        save();
        showProgress();
        if (count) { count.setAttribute("tabindex", "-1"); count.focus(); }
    });
    update(false);
    showProgress();
})();
