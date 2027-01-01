/* Évolution du patrimoine empilée par enveloppe (AF36). `stackSvg` est une fonction pure (données -> texte SVG), testée sous Node ;
   `mountStack` la pose dans la page, la redessine à la bonne largeur et ajoute la lecture d'une date à la souris, au doigt ou aux flèches. */
(function (root) {
    "use strict";

    var COLORS = ["--ra-c1", "--ra-c2", "--ra-c3", "--ra-c4", "--ra-c5", "--ra-c6"];
    var PAD = { left: 4, right: 62, top: 10, bottom: 22 };

    var KIT = typeof module === "object" && module.exports ? require("./page_kit.js") : root.PatrickKit;
    var esc = KIT.esc;

    /* Bandes cumulées : [{kind, low[], high[]}] de bas en haut, et le total. Une valeur négative (liquidités à découvert) compte pour 0 dans
       l'empilement, le total affiché reste le vrai. */
    function bands(data) {
        var n = data.dates.length, base = new Array(n).fill(0), total = new Array(n).fill(0);
        var out = data.kinds.map(function (kind) {
            var low = base.slice(), v = data.values[kind];
            for (var i = 0; i < n; i++) { base[i] += Math.max(v[i], 0); total[i] += v[i]; }
            return { kind: kind, low: low, high: base.slice() };
        });
        return { bands: out, top: Math.max.apply(null, base), total: total };
    }
    function niceStep(top) {
        var raw = top / 4, p = Math.pow(10, Math.floor(Math.log10(raw)));
        return [1, 2, 2.5, 5, 10].map(function (m) { return m * p; }).find(function (s) { return s >= raw - 1e-9; });
    }
    function xAt(data, i, width) {
        var t0 = Date.parse(data.dates[0]), t1 = Date.parse(data.dates[data.dates.length - 1]);
        return PAD.left + (width - PAD.left - PAD.right) * (Date.parse(data.dates[i]) - t0) / (t1 - t0);
    }
    function nearest(data, x, width) {
        var best = 0;
        for (var i = 1; i < data.dates.length; i++) if (Math.abs(xAt(data, i, width) - x) < Math.abs(xAt(data, best, width) - x)) best = i;
        return best;
    }

    function stackSvg(data, width, height, money) {
        var b = bands(data), n = data.dates.length, bottom = height - PAD.bottom;
        if (!(b.top > 0)) return "";
        var y = function (v) { return (bottom - (bottom - PAD.top) * v / b.top).toFixed(1); };
        var x = function (i) { return xAt(data, i, width).toFixed(1); };
        var parts = ['<svg width="' + width + '" height="' + height + '" viewBox="0 0 ' + width + " " + height + '" aria-hidden="true">'];
        b.bands.forEach(function (band, k) {
            var up = [], down = [];
            for (var i = 0; i < n; i++) { up.push(x(i) + "," + y(band.high[i])); down.push(x(n - 1 - i) + "," + y(band.low[n - 1 - i])); }
            var color = "var(" + COLORS[k % COLORS.length] + ")";
            parts.push('<path d="M' + up.join("L") + "L" + down.join("L") + 'Z" fill="' + color + '" fill-opacity=".55" stroke="none"/>');
            parts.push('<path d="M' + up.join("L") + '" fill="none" stroke="' + color + '" stroke-width="1.5"/>');
        });
        for (var s = niceStep(b.top), v = s; v <= b.top * 1.0001; v += s) {
            parts.push('<line x1="' + PAD.left + '" x2="' + (width - PAD.right) + '" y1="' + y(v) + '" y2="' + y(v) + '" stroke="var(--text-3)" stroke-opacity=".45" stroke-dasharray="2 4"/>');
            parts.push('<text x="' + (width - PAD.right + 6) + '" y="' + (+y(v) + 4) + '" font-size="11" fill="var(--text-2)">' + esc(money(v)) + "</text>");
        }
        var years = {}, lastX = -100;
        data.dates.forEach(function (d, i) {
            var year = d.slice(0, 4);
            if (years[year]) return;
            years[year] = true;
            var px = xAt(data, i, width);
            if (px - lastX < 42 || px > width - PAD.right - 26) return;
            lastX = px;
            parts.push('<text x="' + px.toFixed(1) + '" y="' + (height - 6) + '" font-size="11" fill="var(--text-2)">' + year + "</text>");
        });
        parts.push('<line data-cursor y1="' + PAD.top + '" y2="' + bottom + '" stroke="var(--text-3)" visibility="hidden"/></svg>');
        return parts.join("");
    }

    /* Légende et valeurs à la date `i` : du haut de la pile vers le bas, puis le total. */
    function readout(data, i, opts) {
        var total = data.kinds.reduce(function (s, k) { return s + data.values[k][i]; }, 0);
        return { date: data.dates[i], total: opts.money(total),
                 rows: data.kinds.map(function (k, j) { return { label: data.labels[k] || k, color: COLORS[j % COLORS.length], value: opts.money(data.values[k][i]) }; }).reverse() };
    }

    /* Zoom sur une période : [premier, dernier] indices gardés dans les données, `MIN_SHOWN` dates au moins. */
    var MIN_SHOWN = 8;
    function span(from, to, n) {
        var size = Math.max(Math.min(MIN_SHOWN, n), Math.min(n, Math.round(to - from) + 1)), a = Math.max(0, Math.min(n - size, Math.round(from)));
        return [a, a + size - 1];
    }
    function slice(full, win) {
        var values = {};
        full.kinds.forEach(function (k) { values[k] = full.values[k].slice(win[0], win[1] + 1); });
        return Object.assign({}, full, { dates: full.dates.slice(win[0], win[1] + 1), values: values });
    }

    function mountStack(host, data, opts) {
        var full = data, total = data.dates.length, win = [0, total - 1];
        var last = data.dates.length - 1, current = last;
        host.textContent = "";
        var plot = document.createElement("div"), legend = document.createElement("div");
        legend.className = "wealth-stack-legend";
        legend.setAttribute("aria-live", "polite");
        host.appendChild(plot);
        host.appendChild(legend);
        function show(i) {
            current = i;
            var r = readout(data, i, opts), line = plot.querySelector("[data-cursor]");
            legend.textContent = "";
            var day = new Date(r.date + "T00:00:00Z").toLocaleDateString(opts.lang, { timeZone: "UTC", day: "numeric", month: "long", year: "numeric" });
            var add = function (text, color) {
                var item = document.createElement("span");
                item.style.cssText = "display:inline-flex;align-items:center;gap:6px;margin:4px 14px 0 0;font-size:.875rem";
                if (color) {
                    var dot = document.createElement("span");
                    dot.style.cssText = "width:10px;height:10px;border-radius:2px;background:var(" + color + ")";
                    item.appendChild(dot);
                }
                item.appendChild(document.createTextNode(text));
                legend.appendChild(item);
            };
            add(day);
            r.rows.forEach(function (row) { add(row.label + " " + row.value, row.color); });
            add(opts.total + " " + r.total);
            if (line) {
                var x = xAt(data, i, plot.clientWidth).toFixed(1);
                line.setAttribute("x1", x);
                line.setAttribute("x2", x);
                line.setAttribute("visibility", i === last ? "hidden" : "visible");
            }
        }
        function draw() {
            var width = Math.floor(host.clientWidth);
            if (width > 0) {
                var old = plot.querySelector(":scope > svg");             // les boutons de zoom sont dans le même bloc : seul le tracé est remplacé
                if (old) old.remove();
                plot.insertAdjacentHTML("afterbegin", stackSvg(data, width, 240, opts.money));
            }
            show(current);
        }
        plot.addEventListener("pointermove", function (ev) { show(nearest(data, ev.clientX - plot.getBoundingClientRect().left, plot.clientWidth)); });
        plot.addEventListener("pointerleave", function () { show(last); });
        host.onkeydown = function (ev) {
            if (ev.target.closest(".svgz-tools")) return;
            var step = { ArrowLeft: -1, ArrowRight: 1, Home: -last, End: last }[ev.key];
            if (!step) return;
            ev.preventDefault();
            show(Math.max(0, Math.min(last, current + step)));
        };
        draw();
        function look(from, to) { win = span(from, to, total); data = slice(full, win); last = data.dates.length - 1; draw(); show(last); }
        if (root.PatrickZoom && total > MIN_SHOWN) root.PatrickZoom.attach(plot, plot, {
            onlyX: true,
            toUser: function (x) { return { x: x - plot.getBoundingClientRect().left, y: 0 }; },
            zoom: function (f, p) { var i = win[0] + nearest(data, p.x, plot.clientWidth), w = win[1] - win[0], left = (i - win[0]) / Math.max(1, w); look(i - left * w / f, i + (1 - left) * w / f); },
            pan: function (dx) { var w = win[1] - win[0], d = Math.round(dx / Math.max(1, plot.clientWidth) * w) || Math.sign(dx); look(win[0] + d, win[1] + d); },
            select: function (a, b) { look(win[0] + nearest(data, a.x, plot.clientWidth), win[0] + nearest(data, b.x, plot.clientWidth)); },
            reset: function () { look(0, total - 1); },
            zoomed: function () { return win[1] - win[0] < total - 1; }
        });
        if (root.ResizeObserver) {
            var width = host.clientWidth, seen = new root.ResizeObserver(function () {
                if (!host.isConnected || !plot.isConnected) { seen.disconnect(); return; }
                if (host.clientWidth !== width) { width = host.clientWidth; draw(); }
            });
            seen.observe(host);
        }
    }

    // IM33 : mois de dépenses couverts par une épargne disponible ; `null` si une saisie manque.
    function monthsCovered(available, monthly) {
        return isFinite(available) && isFinite(monthly) && available >= 0 && monthly > 0 ? available / monthly : null;
    }

    var api = { monthsCovered: monthsCovered, span: span, slice: slice, stackSvg: stackSvg, bands: bands, readout: readout, nearest: nearest, mountStack: mountStack };
    if (typeof module !== "undefined" && module.exports) module.exports = api;
    root.PatrickWealthCharts = api;
})(typeof window !== "undefined" ? window : globalThis);
