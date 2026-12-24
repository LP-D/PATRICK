/* Page /sante (RA4) : demande chaque contrôle à part et pose sa ligne dès qu'elle est prête. Défauts en tête, contrôles corrects repliés, état
   global quand tout est arrivé. Même page : enregistrement des seuils des disques (AM4). */
(function () {
    "use strict";

    var RANK = { error: 0, warning: 1, unknown: 2 };

    function setup(box) {
        var shown = box.querySelector("[data-shown] tbody"), fold = box.querySelector("[data-correct]");
        var correct = fold.querySelector("tbody"), count = fold.querySelector("[data-correct-count]");
        var badge = box.querySelector("[data-overall-badge]"), labels = JSON.parse(box.dataset.overall);
        var waiting = shown.querySelectorAll("[data-pending]").length;

        function place(row) {
            if (row.dataset.status === "ok") {
                correct.appendChild(row);
                count.textContent = correct.children.length;
                fold.hidden = false;
                return;
            }
            var after = Array.prototype.find.call(shown.children, function (other) {
                return other.dataset.pending || RANK[other.dataset.status] > RANK[row.dataset.status];
            });
            shown.insertBefore(row, after || null);
        }

        function finish() {
            var states = Array.prototype.map.call(box.querySelectorAll("tr[data-status]"), function (row) { return row.dataset.status; });
            var worst = ["error", "warning", "ok"].find(function (s) { return states.indexOf(s) >= 0; }) || "unknown";
            badge.className = "status-badge status-" + (worst === "unknown" ? "pending" : worst);
            badge.textContent = labels[worst];
            box.querySelector("[data-shown]").hidden = !shown.children.length;
        }

        function failed(row) {
            row.cells[1].textContent = box.dataset.unknown;
            row.cells[2].textContent = box.dataset.error + " ";
            var retry = document.createElement("button");
            retry.type = "button"; retry.className = "btn-secondary"; retry.textContent = box.dataset.retry;
            retry.addEventListener("click", function () { row.cells[2].textContent = "…"; ask(row, false); });
            row.cells[2].appendChild(retry);
        }

        function ask(row, first) {
            fetch(box.dataset.url + row.dataset.pending, { headers: { "X-Requested-With": "fetch" } })
                .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.text(); })
                .then(function (html) {
                    var holder = document.createElement("template");
                    holder.innerHTML = html;
                    var ready = holder.content.querySelector("tr");
                    row.remove();
                    if (ready) place(ready);
                })
                .catch(function () { failed(row); })
                .then(function () { if (first) waiting -= 1; if (!waiting) finish(); });
        }
        shown.querySelectorAll("[data-pending]").forEach(function (row) { ask(row, true); });
    }

    var box = document.getElementById("health-live");
    if (box) setup(box);

    var form = document.getElementById("health-limits");
    if (form) form.addEventListener("submit", function (event) {
        event.preventDefault();
        var note = form.querySelector("[data-saved]");
        fetch("/api/app/health-limits", { method: "POST", headers: { "Content-Type": "application/json" },
                                          body: JSON.stringify(Object.fromEntries(new FormData(form))) })
            .then(function (r) { return r.json().then(function (data) { note.textContent = r.ok ? note.dataset.saved : data.error; }); })
            .catch(function () { note.textContent = box ? box.dataset.error : ""; });
    });
})();
