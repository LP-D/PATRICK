/* Clé d'un envoi d'ordre (CO4) : la même tant que le contenu envoyé ne change pas. Un double clic ou un nouvel essai après une coupure
   porte donc la même clé, et le serveur (fund/idempotency.py) n'écrit qu'un ordre. Une nouvelle page repart avec une nouvelle clé. */
(function () {
    "use strict";
    function fresh() {
        var bytes = new Uint8Array(16);
        if (window.crypto && window.crypto.getRandomValues) window.crypto.getRandomValues(bytes);
        else for (var i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
        return Array.prototype.map.call(bytes, function (b) { return ("0" + b.toString(16)).slice(-2); }).join("");
    }
    window.patrickSendKey = function () {
        var body = null, key = null;
        return {
            of: function (request) {
                var text = JSON.stringify(request);
                if (text !== body) { body = text; key = fresh(); }
                return key;
            },
            forget: function () { body = key = null; },
        };
    };
})();
