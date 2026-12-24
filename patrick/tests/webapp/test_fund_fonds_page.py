"""Page /fonds et fragment /api/fund/strategies/{id}/panel : rendu serveur, échappement, i18n, navigation."""
from __future__ import annotations

import re

import fund_support as fs
import pytest
from fastapi.testclient import TestClient

from patrick.webapp import nav_registry
from patrick.webapp.app import app
from patrick.webapp.i18n import core as i18n
from patrick.webapp.i18n import fund as i18n_fund

XSS = "<script>alert(1)</script>"
XSS_ESCAPED = "&lt;script&gt;alert(1)&lt;/script&gt;"


def fonds_html(client, url: str) -> str:
    """La page /fonds et son tableau : la page n'envoie que son cadre, le tableau arrive par /fragments/fund-overview."""
    query = url.partition("?")[2]
    page = client.get(url).text
    if not url.startswith("/fonds"):
        return page
    return page + client.get("/fragments/fund-overview" + ("?" + query if query else "")).text



@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    fs.install(monkeypatch)
    fs.freeze_today(monkeypatch)
    return TestClient(app)


def test_fonds_page_lists_strategies_and_totals(client):
    assert "Aucune stratégie." in fonds_html(client, "/fonds")
    a = fs.make_strategy(client)
    fs.make_strategy(client, "Actions PEA", wrapper="PEA", initial_capital=50_000)
    fs.place(client, a)
    html = fonds_html(client, f"/fonds?strategy={a}")
    assert html.count('class="fund-row') == 2 and f'data-strategy-id="{a}"' in html
    assert "Valeur du fonds" in html and "Capital total" in html and "150 000,00 €" in html
    assert 'id="fund-panel"' in html and '<script src="/static/fonds.js?v=' in html
    assert fs.json_script(html, "fund-selected") == a and 'class="fund-row is-selected"' in html
    assert fs.json_script(fonds_html(client, "/fonds"), "fund-selected") is None


def test_fonds_page_is_available_in_english(client):
    fs.make_strategy(client)
    fund = fonds_html(client, "/fonds?lang=en")
    assert "LP Fund" in fund and "Fund value" in fund and "Valeur du fonds" not in fund


def test_the_old_wealth_simulator_url_redirects_to_the_fund_page(client):
    resp = client.get("/patrimoine-simulation", follow_redirects=False)
    assert resp.status_code == 308 and resp.headers["location"] == "/fonds"
    assert client.get("/patrimoine-simulation").url.path == "/fonds"


def test_navigation_lists_fonds_in_the_simulation_category_and_lights_it_up(client):
    entries = [e.slug for e in nav_registry.entries_for("simulation")]
    assert entries == ["simulate", "fonds", "placements", "strategies"]
    side = fonds_html(client, "/fonds")
    assert 'href="/fonds"' in side and 'href="/patrimoine-simulation"' not in side
    sidebar = re.search(r'<aside class="sidebar".*?</aside>', side, re.DOTALL).group(0)           # le menu en blocs marque aussi la page courante
    current = re.findall(r'<a href="([^"]+)"[^>]*aria-current="page"', sidebar)
    assert current == ["/fonds"]
    assert "/patrimoine-simulation" not in nav_registry.registered_routes()
    assert nav_registry.is_non_page_route("/patrimoine-simulation")


def test_strategy_names_are_escaped_on_the_fund_page_and_in_the_panel(client):
    sid = fs.make_strategy(client, XSS)
    fs.place(client, sid)
    for url in ("/fonds", f"/api/fund/strategies/{sid}/panel"):
        html = fonds_html(client, url)
        assert XSS_ESCAPED in html, url
        assert XSS not in html, url


def test_panel_for_a_strategy_without_positions(client):
    sid = fs.make_strategy(client)
    html = client.get(f"/api/fund/strategies/{sid}/panel").text
    assert "Aucune position ouverte." in html and f'href="/simulate?strategy={sid}"' in html
    assert "Valeur (NAV)" in html and "Historique des ordres (0)" in html
    assert "Positions fermées" not in html and "data-form=" not in html
    assert client.get("/api/fund/strategies/str_missing/panel").status_code == 404


def test_panel_shows_kpis_chart_positions_and_per_position_forms(client):
    sid = fs.make_strategy(client)
    fs.place(client, sid, instrument_kind="equity", symbol="AAPL", quantity=10)
    fs.place(client, sid, instrument_kind="future", side="short", quantity=1, date="2026-01-08",
             spec={"root": "ES", "year": 2026, "month": 12, "stop": 7000})
    fs.place(client, sid, instrument_kind="cfd", symbol="^GSPC", quantity=2, date="2026-01-09", spec={"leverage": 10})
    html = client.get(f"/api/fund/strategies/{sid}/panel").text
    for label in ("Valeur (NAV)", "Réalisé", "Latent", "Frais cumulés", "Volatilité annualisée", "Drawdown max",
                  "Exposition brute", "Levier brut", "Marge utilisée", "Liquidités disponibles", "Cash"):
        assert label in html, label
    chart = fs.json_script(html, "fund-chart-data")
    assert chart["capital"] == 100_000 and len(chart["series"]) > 5
    assert html.count('class="fund-position"') == 3 and html.count('data-form="adjust"') == 3
    assert html.count('data-form="correct"') == 3 and html.count('data-act="delete-position"') == 3
    assert "AAPL" in html and "ESZ26.CME" in html and "^GSPC" in html and "USD · " in html
    assert "éch. 2026-12-18" in html and "10:1" in html and "S 7" in html            # échéance, levier, stop
    assert html.count('value="modify"') == 2                                          # future et CFD seulement
    assert html.count('name="leverage"') == 2                                         # CFD : ajustement et correction
    assert "taux de référence USD" in html                                            # note affichée (FRED non configuré)
    assert 'id="fund-chart"' in html


def test_panel_lists_closed_positions_and_the_order_history(client):
    sid = fs.make_strategy(client)
    pid = fs.place(client, sid, quantity=4)["preview"]["position_id"]
    client.post(f"/api/fund/strategies/{sid}/orders", json={"action": "close", "position_id": pid, "date": "2026-01-12"})
    html = client.get(f"/api/fund/strategies/{sid}/panel").text
    assert "Positions fermées" in html and "Fermée" in html and "2026-01-07 → 2026-01-12" in html
    assert "Historique des ordres (2)" in html and "Ouverture" in html and "Clôture" in html
    assert "Aucune position ouverte." in html and 'class="fund-position"' not in html


def test_panel_flags_manual_prices_and_fees_in_the_history(client):
    sid = fs.make_strategy(client)
    fs.place(client, sid, price=650, fees_mode="manual", fees=3)
    html = client.get(f"/api/fund/strategies/{sid}/panel").text
    assert "650 *" in html.replace(" ", " ") and "3,00 € *" in html


def test_no_untranslated_key_leaks_into_the_pages_in_either_language(client):
    sid = fs.make_strategy(client)
    pid = fs.place(client, sid, instrument_kind="cfd", symbol="^GSPC", quantity=2, spec={"leverage": 10})["preview"][
        "position_id"]
    fs.place(client, sid, symbol="AAPL", quantity=5, date="2026-01-08")
    client.post(f"/api/fund/strategies/{sid}/orders", json={"action": "close", "position_id": pid, "date": "2026-01-12"})
    for lang in ("fr", "en"):
        for url in ("/simulate", "/fonds", f"/api/fund/strategies/{sid}/panel"):
            html = re.sub(r'<script id="i18n-data".*?</script>', "", client.get(f"{url}{'&' if '?' in url else '?'}lang={lang}").text,
                          flags=re.DOTALL)
            assert re.findall(r"\bfund_[a-z_]+\b", html) == [], (url, lang)


def test_dynamic_label_families_are_all_translated():
    expected = {f"fund_kind_{k}" for k in ("equity", "etf", "future", "cfd")}
    expected |= {f"fund_side_{s}" for s in ("long", "short")}
    expected |= {f"fund_status_{s}" for s in ("open", "closed", "stop", "target", "expired")}
    expected |= {f"fund_action_{a}" for a in ("open", "increase", "reduce", "close", "modify")}
    assert expected <= set(i18n_fund.FUND_STRINGS)
    for key, entry in i18n_fund.FUND_STRINGS.items():
        assert entry["fr"] and entry["en"], key
    assert set(i18n.STRINGS) >= set(i18n_fund.FUND_STRINGS)


def test_the_fund_script_uses_only_exposed_and_defined_strings(client):
    js = client.get("/static/fonds.js").text
    used = set(re.findall(r"""['"](fund_[a-z_]+)['"]""", js)) | set(re.findall(r"""I18N\.(fund_[a-z_]+)""", js))
    assert used <= set(i18n.STRINGS), used - set(i18n.STRINGS)
    assert used <= set(i18n.js_strings("fr")), used - set(i18n.js_strings("fr"))


def test_archived_strategies_are_listed_and_can_be_restored_and_archiving_asks_for_confirmation(client):
    archived = fs.make_strategy(client, "Ancienne")
    kept = fs.make_strategy(client, "Garde")
    client.patch(f"/api/fund/strategies/{archived}", json={"archived": True})
    html = fonds_html(client, "/fonds")
    assert 'class="fund-archived"' in html and "Stratégies archivées (1)" in html
    assert re.search(rf'data-act="unarchive"[^>]*data-strategy-id="{archived}"', html)
    assert f'data-strategy-id="{kept}"' in html and html.count('class="fund-row') == 1
    panel = client.get(f"/api/fund/strategies/{kept}/panel").text
    assert re.search(r'data-act="archive"[^>]*data-confirm="[^"]+"', panel)
    client.patch(f"/api/fund/strategies/{archived}", json={"archived": False})
    again = fonds_html(client, "/fonds")
    assert 'class="fund-archived"' not in again and again.count('class="fund-row') == 2


def test_the_correction_form_is_prefilled_with_the_manual_price_and_fees(client):
    sid = fs.make_strategy(client)
    fs.place(client, sid, price=650, fees_mode="manual", fees=3)
    html = client.get(f"/api/fund/strategies/{sid}/panel").text
    correct = html.split('data-form="correct"')[1].split("</form>")[0]
    assert 'value="650.0"' in correct and '<option value="manual" selected>' in correct
    fs.place(client, sid, symbol="TTE.PA", quantity=2, date="2026-01-08")
    second = client.get(f"/api/fund/strategies/{sid}/panel").text.split('data-form="correct"')[2].split("</form>")[0]
    assert '<option value="estimated" selected>' in second and 'name="price" min="0" step="any" value=""' in second


def test_the_fund_header_breaks_the_total_down_by_strategy(client):
    fs.make_strategy(client, "Grande", initial_capital=75_000)
    fs.make_strategy(client, "Petite", wrapper="PEA", initial_capital=25_000)
    html = fonds_html(client, "/fonds")
    block = html.split('class="fund-breakdown"')[1].split("</ul>")[0]
    assert block.count('class="fund-share"') == 2 and "Grande" in block and "Petite" in block
    assert "width: 75.0%" in block and "width: 25.0%" in block


def test_the_positions_table_separates_the_price_effect_from_the_fx_effect(client):
    sid = fs.make_strategy(client)
    fs.place(client, sid, symbol="AAPL", quantity=3)
    html = client.get(f"/api/fund/strategies/{sid}/panel").text
    assert "dont prix €" in html and "dont change €" in html
    assert 'colspan="12"' not in html and 'colspan="13"' in html
    row = html.split('class="fund-position"')[1].split("</tr>")[0]
    assert row.count('class="num pk-mono"') >= 8


def test_the_fund_scripts_never_open_a_native_browser_dialog(client):
    native = re.compile(r"(?<![\w.])(?:window\.)?(?:confirm|prompt|alert)\(")
    for script in ("fonds.js", "simulate.js"):
        found = native.findall(client.get(f"/static/{script}").text)
        assert found == [], (script, found)


def test_the_fonds_page_ships_an_in_page_rename_dialog_and_uses_the_shared_confirmation(client):
    fs.make_strategy(client)
    html = fonds_html(client, "/fonds")
    assert '<dialog id="fund-rename-dialog" class="modal"' in html and 'id="fund-rename-form"' in html
    assert "Nouveau nom de la stratégie" in html and "fund-confirm-dialog" not in html
    assert '<dialog id="confirm-dialog" class="modal"' in html                      # boîte partagée de base_v2.html
    assert "New strategy name" in fonds_html(client, "/fonds?lang=en")
    assert "fund-rename-dialog" not in client.get("/api/fund/strategies/str_x/panel").text    # jamais dans le fragment rechargé


def test_each_strategy_row_has_its_own_delete_button_with_a_confirmation(client):
    a = fs.make_strategy(client, "Macro CTO")
    b = fs.make_strategy(client, "Actions PEA", wrapper="PEA", initial_capital=50_000)

    html = fonds_html(client, "/fonds")

    for sid in (a, b):
        assert f'data-act="delete-strategy" data-strategy-id="{sid}"' in html
    assert html.count('data-act="delete-strategy"') == 2 and "data-confirm=" in html
    assert 'class="fund-row' in html                      # le bouton est dans la ligne, sans ouvrir le panneau


def test_the_row_delete_button_is_translated(client):
    fs.make_strategy(client)
    assert "Supprimer" in fonds_html(client, "/fonds")
    assert "Delete" in fonds_html(client, "/fonds?lang=en")


def test_the_page_opens_without_computing_the_strategies_which_arrive_as_a_fragment(client, monkeypatch):
    """La valeur de chaque stratégie (cotations, moteur : 3 à 5 s sur la vraie base) ne bloque plus l'ouverture de /fonds."""
    from patrick.fund import service

    fs.make_strategy(client)
    real = service.overview
    monkeypatch.setattr(service, "overview", lambda *a, **k: (_ for _ in ()).throw(AssertionError("calcul avant l'affichage")))
    page = client.get("/fonds").text
    assert 'data-lazy-url="/fragments/fund-overview"' in page and 'class="fund-row' not in page
    assert 'id="fund-panel"' in page and 'id="fund-rename-dialog"' in page
    monkeypatch.setattr(service, "overview", real)
    assert 'class="fund-row' in client.get("/fragments/fund-overview").text


def test_panel_orders_can_be_filtered_copied_and_marked(client):
    """AF3, AF4, IM2, QT1 et QT2 dans le panneau."""
    sid = fs.make_strategy(client, category="lab")
    fs.place(client, sid)
    html = client.get(f"/api/fund/strategies/{sid}/panel").text
    assert html.count("<tr data-order ") == 1 and 'data-side="long"' in html and 'data-result="open"' in html
    assert re.search(r'href="/simulate\?copie=\d+"', html) and "data-order-filter" in html
    assert fs.json_script(html, "fund-chart-data")["marks"] == [{"t": "2026-01-07", "buy": 1, "sell": 0}]
    assert 'data-form="impact"' in html and "Taille limite" in html
    url = f"/api/fund/strategies/{sid}"
    assert client.patch(url, json={"impact_coef": 0.7}).status_code == 200
    assert 'name="impact_coef" min="0" max="5" step="any" value="0.7"' in client.get(url + "/panel").text
    assert client.patch(url, json={"impact_coef": 50}).status_code == 400
    quant = fs.make_strategy(client, "Quant")
    assert 'data-form="impact"' not in client.get(f"/api/fund/strategies/{quant}/panel").text


def test_orders_can_be_imported_into_a_laboratory_fund(client):
    """IM4 : le formulaire n'existe que pour un fonds du laboratoire ; l'aperçu n'écrit rien."""
    lab, quant = fs.make_strategy(client, category="lab"), fs.make_strategy(client, "Quant")
    assert 'data-form="csv"' in client.get(f"/api/fund/strategies/{lab}/panel").text
    assert 'data-form="csv"' not in client.get(f"/api/fund/strategies/{quant}/panel").text
    url, body = f"/api/fund/strategies/{lab}/orders/import", {"csv": "date;symbole;sens;quantité\n2026-01-08;MC.PA;achat;2\n"}
    assert client.post(url, json=body).json()["to_write"] == 1
    assert "data-order " not in client.get(f"/api/fund/strategies/{lab}/panel").text
    assert client.post(url, json={**body, "commit": True}).json()["written"] == 1
    assert client.get(f"/api/fund/strategies/{lab}/panel").text.count("<tr data-order ") == 1
    assert client.post(url, json={}).status_code == 400
