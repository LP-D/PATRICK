/* Accord en nombre des textes composés dans le navigateur : même règle que `webapp/i18n/plural.py`.
   `PatrickPlural(gabarit, variables)` rend le gabarit accordé, variables `{…}` intactes : « {n} run(s) » -> « {n} runs »,
   « {n} modèle(s) ne (sait|savent) » -> « {n} modèle ne sait ». La dernière variable NUMÉRIQUE qui précède décide. */
(function (root) {
    "use strict";

    var TOKEN = /\{(\w+)[^{}]*\}|(\p{L}{2,})\((s|es|x|aux|ies)\)|\(([^()|{}]*)\|([^()|{}]*)\)/gu;

    function number(value) {
        if (typeof value === "number") return isFinite(value) ? value : null;
        if (typeof value !== "string") return null;
        var text = value.trim().replace(/(\d)[   ](?=\d{3}(?!\d))/g, "$1");
        return /^[+-]?\d+(?:[.,]\d+)?$/.test(text) ? parseFloat(text.replace(",", ".")) : null;
    }

    function inflect(word, ending, plural) {
        if (ending === "aux") return plural && /al$/.test(word) ? word.slice(0, -2) + "aux" : word;
        if (ending === "ies") return (/y$/.test(word) ? word.slice(0, -1) : word) + (plural ? "ies" : "y");
        return plural ? word + ending : word;
    }

    function agree(template, values, lang) {
        template = String(template);
        if (!values || template.indexOf("(") === -1) return template;
        lang = lang || (root.document && root.document.documentElement.lang) || "fr";
        var count = null;
        return template.replace(TOKEN, function (all, name, word, ending, one, many) {
            if (name !== undefined) {
                var n = number(values[name]);
                if (n !== null) count = n;
                return all;
            }
            if (count === null) return all;
            var plural = lang === "fr" ? Math.abs(count) >= 2 : Math.abs(count) !== 1;
            return word !== undefined ? inflect(word, ending, plural) : (plural ? many : one);
        });
    }

    root.PatrickPlural = agree;
    if (typeof module !== "undefined" && module.exports) module.exports = { agree: agree };
})(typeof window !== "undefined" ? window : globalThis);
