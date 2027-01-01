/* Zoom des graphiques SVG (ADR 0052), avec les mêmes gestes que `chart_kit.js` : glisser = agrandir la zone, Ctrl + molette = zoom sous le
   pointeur, Maj + glisser = déplacer, double-clic = vue initiale, et trois boutons (+, −, vue initiale) utilisables au clavier (flèches = déplacer).

   `PatrickZoom.attach(hôte, svg, vue)` pose boutons et gestes ; `vue` dit comment zoomer :
     zoom(facteur, point) · pan(dx, dy) · select(a, b) · reset() · zoomed() ; points en unités du `viewBox`
   (ou de `vue.toUser`) ; `noDrag` : le glisser sert déjà ; `onlyX` : seul l'axe horizontal grossit.
   `analysis_kit.js` range la sienne dans `svg.patrickView` : elle redessine ses axes. Les autres SVG (rendus par le serveur, `placements.js`, `strategies.js`) sont trouvés
   tout seuls par leur classe, y compris ceux ajoutés plus tard, et agrandis par leur `viewBox`. */
(function (root) {
    "use strict";
    var CHARTS = ".pl-dist-box > svg, .pl-dist, .pl-qq, .pl-bars, .pl-scatter, .pl-chart > svg, .fund-scatter, .mc-svg, .night-gantt, .ps-chart, .earn-chart, .shap-waterfall, .sh-hist svg, .fund-draws";
    var MAX = 40, MOVED = 5;

    // ------------------------------------------------------------------ calculs purs (testés par node)
    function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
    /* Un axe agrandi : écran = k × dessin + t. Le dessin couvre toujours toute la fenêtre [lo, hi]. */
    function axisFit(k, t, lo, hi) { k = clamp(k, 1, MAX); return { k: k, t: clamp(t, hi - k * hi, lo - k * lo) }; }
    function axisZoom(a, f, at, lo, hi) { var k = clamp(a.k * f, 1, MAX); return axisFit(k, at - (at - a.t) * k / a.k, lo, hi); }
    function axisSelect(a, from, to, lo, hi) {
        var k = clamp(a.k * (hi - lo) / Math.max(1e-9, to - from), 1, MAX);
        return axisFit(k, lo - (from - a.t) * k / a.k, lo, hi);
    }
    /* Fenêtre [x, y, l, h] d'un `viewBox`, gardée dans l'image et à ses proportions. */
    function boxFit(box, full) {
        var w = clamp(box[2], full[2] / MAX, full[2]), h = w * full[3] / full[2];
        return [clamp(box[0], full[0], full[0] + full[2] - w), clamp(box[1], full[1], full[1] + full[3] - h), w, h];
    }
    function boxZoom(box, f, p, full) { return boxFit([p.x - (p.x - box[0]) / f, p.y - (p.y - box[1]) / f, box[2] / f], full); }
    function boxSelect(a, b, full) {
        var w = Math.max(b.x - a.x, (b.y - a.y) * full[2] / full[3]);
        return boxFit([(a.x + b.x - w) / 2, (a.y + b.y - w * full[3] / full[2]) / 2, w], full);
    }
    var maths = { axisFit: axisFit, axisZoom: axisZoom, axisSelect: axisSelect, boxFit: boxFit, boxZoom: boxZoom, boxSelect: boxSelect, CHARTS: CHARTS };
    if (typeof module !== "undefined" && module.exports) { module.exports = maths; return; }

    // ------------------------------------------------------------------ boutons et gestes
    var ICONS = { out: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3M8 11h6"/>', in: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3M11 8v6M8 11h6"/>',
                  reset: '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>' };
    function tr(key, fallback) { return (root.I18N || {})[key] || fallback; }
    function button(kind, label, run) {
        var b = document.createElement("button");
        b.type = "button"; b.className = "pp-btn"; b.title = label; b.setAttribute("aria-label", label);
        b.innerHTML = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' + ICONS[kind] + "</svg>";
        b.addEventListener("click", run);
        return b;
    }
    /* Point de l'écran → unités du `viewBox` (juste même zoomé, étiré ou centré, contrairement à un rapport de largeurs). */
    function toUser(svg, x, y) { var m = svg.getScreenCTM(); return m ? new DOMPoint(x, y).matrixTransform(m.inverse()) : { x: 0, y: 0 }; }

    function attach(host, svg, view) {
        if (svg.hasAttribute("data-zoom")) return;
        svg.setAttribute("data-zoom", "");
        host.classList.add("svgz");
        var bar = document.createElement("div");
        bar.className = "svgz-tools";
        var title = svg.getAttribute("aria-label");
        bar.setAttribute("role", "group");
        bar.setAttribute("aria-label", tr("chart_zoom", "Zoom") + (title ? " : " + title : ""));
        var user = view.toUser || function (x, y) { return toUser(svg, x, y); };
        function center() { var r = svg.getBoundingClientRect(); return user(r.left + r.width / 2, r.top + r.height / 2); }
        function sync() { var on = view.zoomed(); host.toggleAttribute("data-zoomed", on); out.disabled = !on; reset.disabled = !on; }
        function act(fn) { return function () { fn(); sync(); }; }
        var out = button("out", tr("chart_zoom_out", "Zoom out"), act(function () { view.zoom(0.6, center()); }));
        var inn = button("in", tr("chart_zoom_in", "Zoom in"), act(function () { view.zoom(1 / 0.6, center()); }));
        var reset = button("reset", tr("chart_reset", "Reset zoom"), act(view.reset));
        [out, inn, reset].forEach(function (b) { bar.appendChild(b); });
        if (root.matchMedia("(hover: none)").matches) host.querySelectorAll(":scope > .ra-png").forEach(function (b) { bar.appendChild(b); });
        host.appendChild(bar);
        bar.addEventListener("keydown", function (ev) {
            var step = { ArrowLeft: [-60, 0], ArrowRight: [60, 0], ArrowUp: [0, -40], ArrowDown: [0, 40] }[ev.key];
            if (!step || !view.zoomed()) return;
            ev.preventDefault();
            var r = svg.getBoundingClientRect(), a = user(r.left, r.top), b = user(r.left + step[0], r.top + step[1]);
            view.pan(b.x - a.x, b.y - a.y); sync();
        });
        svg.addEventListener("wheel", function (ev) {
            if (!ev.ctrlKey && !ev.metaKey) return;               // sans Ctrl, la page défile
            ev.preventDefault();
            view.zoom(ev.deltaY < 0 ? 1.25 : 0.8, user(ev.clientX, ev.clientY)); sync();
        }, { passive: false });
        svg.addEventListener("dblclick", act(view.reset));

        var drag = null, mark = null;
        svg.addEventListener("pointerdown", function (ev) {
            var panning = ev.shiftKey || ev.pointerType === "touch";
            if (ev.button !== 0 || (view.noDrag && !panning) || (panning && !view.zoomed())) return;
            drag = { x: ev.clientX, y: ev.clientY, lx: ev.clientX, ly: ev.clientY, pan: panning, moved: false, id: ev.pointerId };
        });
        svg.addEventListener("pointermove", function (ev) {
            if (!drag || ev.pointerId !== drag.id) return;
            if (!drag.moved) {
                if (Math.abs(ev.clientX - drag.x) + Math.abs(ev.clientY - drag.y) < MOVED) return;
                drag.moved = true;
                svg.setPointerCapture(ev.pointerId);              // seulement une fois parti : un simple clic garde sa cible (lien, point)
            }
            if (drag.pan) {
                var a = user(drag.lx, drag.ly), b = user(ev.clientX, ev.clientY);
                view.pan(a.x - b.x, a.y - b.y);
                drag.lx = ev.clientX; drag.ly = ev.clientY;
                return;
            }
            var r = host.getBoundingClientRect();
            if (!mark) { mark = document.createElement("div"); mark.className = "svgz-mark"; host.appendChild(mark); }
            mark.style.left = Math.min(drag.x, ev.clientX) - r.left + "px";
            mark.style.width = Math.abs(ev.clientX - drag.x) + "px";
            mark.style.top = (view.onlyX ? svg.getBoundingClientRect().top : Math.min(drag.y, ev.clientY)) - r.top + "px";
            mark.style.height = (view.onlyX ? svg.getBoundingClientRect().height : Math.abs(ev.clientY - drag.y)) + "px";
        });
        function end(ev) {
            if (!drag || ev.pointerId !== drag.id) return;
            var d = drag; drag = null;
            if (mark) { mark.remove(); mark = null; }
            if (!d.moved || ev.type === "pointercancel") return;
            function mute(e) { e.preventDefault(); e.stopPropagation(); }       // la fin du glisser n'est pas un clic sur un point ou un lien
            svg.addEventListener("click", mute, true);
            setTimeout(function () { svg.removeEventListener("click", mute, true); }, 0);
            if (!d.pan && Math.abs(ev.clientX - d.x) > 8) {
                var a = user(Math.min(d.x, ev.clientX), Math.min(d.y, ev.clientY)), b = user(Math.max(d.x, ev.clientX), Math.max(d.y, ev.clientY));
                view.select(a, b);
            }
            sync();
        }
        svg.addEventListener("pointerup", end);
        svg.addEventListener("pointercancel", end);
        sync();
    }

    /* Vue par `viewBox` : tout le dessin grossit, axes compris. */
    function boxView(svg) {
        var vb = svg.viewBox.baseVal, full = [vb.x, vb.y, vb.width, vb.height], box = full.slice();
        function put(b) { box = b; svg.setAttribute("viewBox", b.map(function (v) { return +v.toFixed(3); }).join(" ")); }
        return {
            zoom: function (f, p) { put(boxZoom(box, f, p, full)); },
            pan: function (dx, dy) { put(boxFit([box[0] + dx, box[1] + dy, box[2]], full)); },
            select: function (a, b) { put(boxSelect(a, b, full)); },
            reset: function () { put(full.slice()); },
            zoomed: function () { return box[2] < full[2] * 0.999; }
        };
    }
    function scan() {
        document.querySelectorAll("svg.ra-chart:not([data-zoom])").forEach(function (svg) {
            if (svg.patrickView) attach(svg.parentNode, svg, svg.patrickView);
        });
        document.querySelectorAll(CHARTS).forEach(function (svg) {
            if (svg.tagName.toLowerCase() !== "svg" || svg.hasAttribute("data-zoom") || !svg.viewBox.baseVal || !svg.viewBox.baseVal.width) return;
            var wrap = document.createElement("div");
            svg.parentNode.insertBefore(wrap, svg);
            wrap.appendChild(svg);
            attach(wrap, svg, boxView(svg));
        });
    }
    root.PatrickZoom = Object.assign({ attach: attach, toUser: toUser }, maths);
    var waiting = 0;
    function later() { if (!waiting) waiting = setTimeout(function () { waiting = 0; scan(); }, 30); }
    function start() {
        scan();
        new MutationObserver(function (changes) {
            if (changes.some(function (c) { return c.addedNodes.length; })) later();
        }).observe(document.getElementById("main") || document.body, { childList: true, subtree: true });
    }
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})(typeof window !== "undefined" ? window : this);
