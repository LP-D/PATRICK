"""CSV import of movements (`wealth/importer.py`) and symbol resolution
(`wealth/symbols.py`): a broker export goes in as it is, every position
gets a Yahoo symbol that prices it -- never a homonym (AXS the crypto is
not AXS the NYSE insurer)."""
from __future__ import annotations

import pytest

from patrick.wealth import importer, ledger, symbols

# Shape of a Trade Republic "Exportation de transactions" -- every date, quantity, price and amount is
# invented (round figures, no connection with any real account).
TR_CSV = """\
"datetime","date","account_type","category","type","asset_class","name","symbol","shares","price","amount","fee","tax","currency","description"
"2024-03-11T09:00:00Z","2024-03-11","DEFAULT","CASH","TRANSFER_INSTANT_INBOUND","","Jane Doe","","","","100.000000","","","EUR","Incoming transfer from Jane Doe (FR7630006000011234567890189)"
"2024-03-11T09:02:00Z","2024-03-11","DEFAULT","TRADING","BUY","STOCK","Thales","FR0000121329","0.5000000000","200.0000000000","-100.00","-1.00","-0.40","EUR","Buy trade FR0000121329 THALES"
"2024-03-11T09:03:00Z","2024-03-11","PEA","CASH","PEA_MARKETING","","","","","","1.000000","","","EUR","PEA activation"
"2024-03-11T09:10:00Z","2024-03-11","DEFAULT","CASH","CUSTOMER_INPAYMENT","","Jane Doe","","","","10.100000","-0.10","","EUR","Apple Pay Top up"
"2024-03-11T09:11:00Z","2024-03-11","DEFAULT","TRADING","BUY","CRYPTO","Axie Infinity","AXS","10.0000000000","1.0000000000","-10.00","-1.00","","EUR","Buy trade XF000AXS0014 Axie Infinity"
"2024-03-11T09:20:00Z","2024-03-11","DEFAULT","TRADING","BUY","STOCK","Amazon.com","US0231351067","0.0500000000","200.0000000000","-10.00","","","EUR","Buy trade US0231351067 AMAZON.COM INC."
"2024-03-11T09:20:01Z","2024-03-11","DEFAULT","CASH","REFERRAL","","","","","","10.000000","","","EUR","Onboarding cash reward"
"2024-03-11T09:30:00Z","2024-03-11","DEFAULT","CASH","TRANSFER_OUT","","","","","","-80.000000","","","EUR","Versement PEA"
"2024-03-11T09:30:00Z","2024-03-11","PEA","CASH","TRANSFER_IN","","","","","","80.000000","","","EUR","Versement PEA"
"2024-03-11T09:31:00Z","2024-03-11","PEA","TRADING","BUY","STOCK","TotalEnergies","FR0000120271","1.0000000000","80.0000000000","-80.00","-0.40","-0.30","EUR","Buy trade FR0000120271"
"2024-03-15T14:00:00Z","2024-03-15","PEA","TRADING","SELL","STOCK","TotalEnergies","FR0000120271","-1.0000000000","79.0000000000","79.00","-0.40","","EUR","Sell trade FR0000120271"
"2024-03-15T14:10:00Z","2024-03-15","DEFAULT","CASH","TRANSFER_IN","","","","","","78.600000","","","EUR","Retrait PEA"
"2024-03-15T14:10:00Z","2024-03-15","PEA","CASH","TRANSFER_OUT","","","","","","-78.600000","","","EUR","Retrait PEA"
"""

# What Yahoo's search answers (checked 2026-09-30): the ISIN of Amazon only
# finds the Nasdaq listing, its name also finds Xetra.
YAHOO = {
    "FR0000121329": [{"symbol": "HO.PA", "quoteType": "EQUITY"}],
    "FR0000120271": [{"symbol": "TTE.PA", "quoteType": "EQUITY"}],
    "US0231351067": [{"symbol": "AMZN", "quoteType": "EQUITY"}],
    "Amazon.com": [{"symbol": "AMZN", "quoteType": "EQUITY"}, {"symbol": "SAMZN=F", "quoteType": "FUTURE"},
                   {"symbol": "AMZ.DE", "quoteType": "EQUITY"}],
}


def _search(calls=None):
    def search(query):
        if calls is not None:
            calls.append(query)
        return YAHOO.get(query, [])
    return search


def test_trade_republic_export_is_imported_whole_with_priced_symbols():
    out = importer.parse_csv(TR_CSV.encode(), resolve=symbols.make_resolver("EUR", search=_search()))
    assert out["errors"] == [] and out["sources"] == {"DEFAULT": 7, "DEFAULT · Crypto": 1, "PEA": 5}
    by_line = {}
    for r in out["rows"]:
        by_line.setdefault(r["line"], []).append(r)

    # `date` wins over `datetime`, `type` over `category`.
    assert out["columns"]["date"] == "ts" and out["columns"]["type"] == "kind" and "category" not in out["columns"]
    thales = by_line[3][0]
    assert (thales["kind"], thales["symbol"], thales["fees"]) == ("buy", "HO.PA", pytest.approx(1.40))
    axs = by_line[6][0]
    assert axs["symbol"] == "AXS-EUR" and axs["amount"] == pytest.approx(-11.0, abs=1e-4)
    assert by_line[7][0]["symbol"] == "AMZ.DE"                            # EUR listing found by name
    assert by_line[12][0]["kind"] == "sell" and by_line[12][0]["quantity"] == 1.0   # -1 shares
    assert [r["kind"] for r in by_line[5]] == ["deposit", "fee"]           # top-up fee booked apart
    assert by_line[4][0]["kind"] == by_line[8][0]["kind"] == "interest"    # broker bonuses = income
    assert [by_line[i][0]["kind"] for i in (9, 10, 13, 14)] == ["withdrawal", "deposit", "deposit", "withdrawal"]
    assert "FR76" in by_line[2][0]["note"] and "1234567890189" not in by_line[2][0]["note"]  # IBAN masked

    plan = importer.plan_import(out["rows"], {}, "acc", {})
    assert [p["line"] for p in plan if p["status"] == "virement interne"] == [9, 10, 13, 14]
    # Same cash as the broker: 100 - 101.40 + 10.10 - 0.10 - 11 - 10 + 10 + 1 - 80.70 + 78.60.
    cash = sum(p["amount"] for p in plan if not p["status"])
    assert cash == pytest.approx(100 - 101.40 + 10.10 - 0.10 - 11 - 10 + 10 + 1 - 80.70 + 78.60, abs=0.01)


def test_crypto_is_never_its_stock_homonym():
    resolve = symbols.make_resolver("EUR", search=None)
    assert resolve("AXS", "Axie Infinity", "CRYPTO") == ("AXS-EUR", None)
    assert resolve("", "Bitcoin", None, "Buy trade XF000BTC0017 Bitcoin")[0] == "BTC-EUR"
    assert resolve("BTC-USD", None, "CRYPTO")[0] == "BTC-USD"
    assert resolve("AXS", None, "STOCK") == ("AXS", None)     # a stock ticker is trusted as given
    assert symbols.make_resolver("USD", search=None)("ETH", None, "crypto")[0] == "ETH-USD"


def test_isin_resolution_prefers_the_account_currency_and_says_when_it_cannot():
    calls = []
    resolve = symbols.make_resolver("EUR", search=_search(calls))
    assert resolve("US0231351067", "Amazon.com") == ("AMZ.DE", None)
    assert resolve("US0231351067", "Amazon.com") == ("AMZ.DE", None)
    assert calls == ["US0231351067", "Amazon.com"]              # memoised
    sym, warning = resolve("US0231351067", None)
    assert sym == "AMZN" and "hors EUR" in warning
    sym, warning = resolve("XS0000000009", "Inconnu SA")
    assert sym == "XS0000000009" and "introuvable" in warning
    sym, warning = symbols.make_resolver("EUR", search=None)("FR0000121329")
    assert sym == "FR0000121329" and "hors ligne" in warning
    assert resolve("", None, None, "Achat FR0000121329 THALES") == ("HO.PA", None)


def test_any_reasonable_format_is_read():
    csv_text = ("Relevé de compte\nPériode : septembre 2026\n\n"
                "Date;Libellé;Débit;Crédit\n"
                "18 sept. 2026;VIR SEPA RECU DE MOI;;1 234,56 €\n"
                "19/09/26;PRLV FRAIS TENUE;(2,50);\n"
                "20.09.2026;Opération mystère;;3,00\n"
                "21/09/2026;Rien;;\n").encode("cp1252")
    out = importer.parse_csv(csv_text)
    assert [(r["ts"], r["kind"], r["amount"]) for r in out["rows"]] == [
        ("2026-09-18", "deposit", 1234.56), ("2026-09-19", "fee", -2.5), ("2026-09-20", "deposit", 3.0)]
    assert [w["line"] for w in out["warnings"]] == [7] and [e["line"] for e in out["errors"]] == [8]


@pytest.mark.parametrize("raw, expected", [
    ("1 234,56", "1234.56"), ("1.234,56", "1234.56"), ("1,234.56", "1234.56"), ("(12,50)", "-12.50"),
    ("12,50-", "-12.50"), ("-78.690000", "-78.690000"), ("€ 3", "3"), ("1e-3", "1e-3"), ("", ""),
])
def test_numbers_in_every_local_format(raw, expected):
    assert importer._clean_number(raw) == expected


def test_quantity_or_price_is_derived_from_the_amount_when_missing():
    out = importer.parse_csv("date;type;symbole;quantité;prix;montant\n"
                             "02/01/2024;achat;MC.PA;2;;-1400\n"
                             "03/01/2024;achat;MC.PA;;700;1400\n"
                             "04/01/2024;;MC.PA;-1;700;\n")
    assert [(r["kind"], r["quantity"], r["price"]) for r in out["rows"]] == [
        ("buy", 2, 700), ("buy", 2, 700), ("sell", 1, 700)]


def test_reimporting_a_file_skips_what_is_already_there():
    rows = importer.parse_csv("date;type;montant\n02/01/2024;versement;100\n02/01/2024;versement;100\n")["rows"]
    existing = {"acc": [{**ledger.normalize_movement({"kind": "deposit", "ts": "2024-01-02", "amount": 100})}]}
    plan = importer.plan_import(rows, {}, "acc", existing)
    assert [p["status"] for p in plan] == ["doublon", ""]    # two identical deposits, one already booked


# ------------------------------------------------------------------ pockets (CTO / bonds / crypto)

BOND_LINES = """\
"2024-04-02T09:00:00Z","2024-04-02","DEFAULT","CASH","TRANSFER_INBOUND","","Jane Doe","","","","1000.000000","","","EUR","Incoming transfer"
"2024-04-02T10:00:00Z","2024-04-02","DEFAULT","TRADING","BUY","BOND","Nov. 2032","FR001400BKZ3","1000.0000000000","0.9000000000","-907.00","-1.00","","EUR","Buy trade FR001400BKZ3 FRANKREICH 22/32 O.A.T."
"2024-11-25T10:00:00Z","2024-11-25","DEFAULT","CASH","INTEREST_PAYMENT","BOND","Nov. 2032","FR001400BKZ3","1000.0000000000","","20.000000","","","EUR","Interest payment"
"2024-12-02T10:00:00Z","2024-12-02","DEFAULT","TRADING","SELL","CRYPTO","Axie Infinity","AXS","-10.0000000000","0.5000000000","5.00","-1.00","","EUR","Sell trade XF000AXS0014 Axie Infinity"
"""
ACCOUNTS = [{"account_id": "cto", "name": "Compte titres", "kind": "CTO", "mode": "real"},
            {"account_id": "bonds", "name": "Obligataire", "kind": "CTO", "mode": "real"},
            {"account_id": "coins", "name": "Crypto", "kind": "AUTRE", "mode": "real"},
            {"account_id": "pea", "name": "PEA d'une autre banque", "kind": "PEA", "mode": "real"},
            {"account_id": "sandbox", "name": "Crypto bis", "kind": "AUTRE", "mode": "fictive"}]


def _pocket_rows():
    out = importer.parse_csv((TR_CSV + BOND_LINES).encode(), resolve=symbols.make_resolver("EUR", search=_search()))
    assert out["errors"] == []
    return out["rows"]


def _written(plan):
    books = {}
    for p in plan:
        if not p["status"]:
            books.setdefault(p["target"], []).append(p)
    return books


def test_bonds_and_crypto_get_their_own_account_and_no_pocket_goes_negative():
    rows = _pocket_rows()
    mapping = importer.suggest_mapping(rows, ACCOUNTS, "cto", {})
    # The PEA of the export is not the PEA held elsewhere: skipped until the user chooses.
    assert mapping == {"DEFAULT": "cto", "DEFAULT · Crypto": "coins", "DEFAULT · Obligations": "bonds", "PEA": ""}
    books = _written(importer.plan_import(rows, mapping, "cto", {}))
    assert {r["symbol"] for r in books["coins"] if r["symbol"]} == {"AXS-EUR"}
    assert {r["symbol"] for r in books["bonds"] if r["symbol"]} == {"FR001400BKZ3"}      # the coupon follows the bond
    assert not {"AXS-EUR", "FR001400BKZ3"} & {r["symbol"] for r in books["cto"]}
    for acc in ("coins", "bonds"):
        assert sum(r["amount"] for r in books[acc]) == pytest.approx(0.0, abs=1e-6)
    # The split moves cash around, it neither creates nor destroys any.
    merged = _written(importer.plan_import(rows, {"DEFAULT": "cto", "PEA": ""}, "cto", {}))
    assert set(merged) == {"cto"} and not any(importer.is_pocket_transfer(r) for r in merged["cto"])
    assert sum(r["amount"] for b in books.values() for r in b) == pytest.approx(sum(r["amount"] for r in merged["cto"]), abs=1e-6)


def test_reimporting_a_split_file_writes_nothing():
    rows = _pocket_rows()
    books = _written(importer.plan_import(rows, importer.suggest_mapping(rows, ACCOUNTS, "cto", {}), "cto", {}))
    mapping = importer.suggest_mapping(rows, ACCOUNTS, "bonds", books)     # dropped on another account: same mapping
    assert mapping["DEFAULT"] == "cto" and mapping["DEFAULT · Obligations"] == "bonds"
    assert _written(importer.plan_import(rows, mapping, "bonds", books)) == {}


def test_a_deposit_booked_with_the_bonds_is_not_written_again_in_the_cto():
    rows = _pocket_rows()
    by_hand = [r for r in rows if r["ts"] == "2024-04-02"]                 # the 1,000 deposit and the bond it paid for
    existing = {"bonds": by_hand}
    plan = importer.plan_import(rows, importer.suggest_mapping(rows, ACCOUNTS, "cto", existing), "cto", existing)
    deposit = next(p for p in plan if p["kind"] == "deposit" and p["amount"] == 1000 and p["line"])
    assert deposit["target"] == "cto" and deposit["status"] == "doublon autre compte"
    assert not any(importer.is_pocket_transfer(p) and p["ts"] == "2024-04-02" for p in plan)


def test_a_trade_typed_with_a_rounded_quantity_is_not_sold_twice():
    rows = _pocket_rows()
    sale = next(r for r in rows if r["symbol"] == "AXS-EUR" and r["kind"] == "sell")
    typed = {**sale, "quantity": 9.9999, "amount": 3.99995}
    plan = importer.plan_import([sale], {"DEFAULT": "cto"}, "cto", {"cto": [typed]})
    assert [p["status"] for p in plan] == ["écart de saisie"]
    other = {**sale, "quantity": 4.0, "amount": 1.0}                        # another sale, not a typo
    assert [p["status"] for p in importer.plan_import([sale], {"DEFAULT": "cto"}, "cto", {"cto": [other]})] == [""]


def test_a_file_without_an_account_column_is_never_split():
    csv = "Date;Type;ISIN;Nom;Quantité;Prix;Montant\n02/04/2024;Achat;FR001400BKZ3;OAT 2% 25/11/2032;1000;0,90;-907,00\n"
    out = importer.parse_csv(csv)
    assert out["sources"] == {} and out["rows"][0]["source"] is None
    assert len(importer.plan_import(out["rows"], {}, "acc", {})) == 1
