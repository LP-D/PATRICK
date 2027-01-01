// Réglages du pilote envoyés par /fonds (`static/fonds.js`, autoSettings) : seuls les champs modifiés partent (VF17).
const assert = require("assert"), fs = require("fs"), path = require("path");
const src = fs.readFileSync(path.join(__dirname, "../../patrick/webapp/static/fonds.js"), "utf8");
const body = src.slice(src.indexOf("    function untouched(el)"), src.indexOf("    function fill(text"));
const autoSettings = new Function(body + "\nreturn autoSettings;")();

const input = (name, saved, value) => ({ tagName: "INPUT", type: "number", name, defaultValue: saved, value: value === undefined ? saved : value });
const check = (name, saved, checked) => ({ tagName: "INPUT", type: "checkbox", name, defaultChecked: saved, checked });
const select = (name, values, saved, value) => ({ tagName: "SELECT", type: "select-one", name, value, selectedIndex: values.indexOf(value), options: values.map((v) => ({ defaultSelected: v === saved })) });
const box = (...fields) => ({ querySelectorAll: () => fields });

const weights = ["inverse_vol", "risk_parity", "risk_parity_signed"];
assert.deepStrictEqual(autoSettings(box(input("gross", "33"), input("max_drawdown", ""), input("stress_exposure", ""), input("no_trade_multiple", ""),
    check("allow_short", true, true), select("weighting", weights, "risk_parity_signed", "risk_parity_signed"), select("vol_model", ["trailing", "har"], null, "trailing"))), {});
assert.deepStrictEqual(autoSettings(box(input("gross", "33"), input("stress_exposure", "", "50"), input("no_trade_multiple", "", "1"), check("allow_short", true, false),
    select("weighting", weights, "inverse_vol", "risk_parity"))), { stress_exposure: 0.5, no_trade_multiple: 1, allow_short: false, weighting: "risk_parity" });
assert.deepStrictEqual(autoSettings(box(input("stress_exposure", "50", ""), input("no_trade_multiple", "1", ""), input("max_drawdown", "20", ""))),
    { stress_exposure: 1, no_trade_multiple: 0, max_drawdown: null });
