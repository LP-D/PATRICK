"""Chaînes FR/EN du moteur de graphiques commun (`static/chart_kit.js`) et des messages JS qui n'avaient pas de clé. Fusionnées dans
`i18n.STRINGS` ; `CHART_JS_KEYS` complète `i18n.js_strings` (lues par les scripts via `window.I18N`, sur toutes les pages)."""
from __future__ import annotations


def _s(fr: str, en: str) -> dict[str, str]:
    return {"fr": fr, "en": en}


CHART_STRINGS: dict[str, dict[str, str]] = {
    "chart_zoom": _s("Zoom", "Zoom"),
    "chart_zoom_in": _s("Zoom avant", "Zoom in"),
    "chart_zoom_out": _s("Zoom arrière", "Zoom out"),
    "chart_log": _s("Échelle logarithmique", "Log scale"),
    "chart_full": _s("Plein écran", "Full screen"),
    "chart_reset": _s("Vue initiale", "Reset zoom"),
    "chart_export_png": _s("Image (PNG)", "Image (PNG)"),
    "chart_export_csv": _s("Données (CSV)", "Data (CSV)"),
    "chart_hint": _s("Glisser : zoomer · clic : épingler · double-clic : tout effacer", "Drag: zoom · click: pin · double-click: reset"),
    "chart_empty": _s("Aucune donnée à tracer.", "No data to plot."),
    "chart_aria": _s(
        "{title} : {n} points du {from} au {to}, de {min} à {max}. Glisser pour zoomer, double-clic pour revenir à la vue initiale.",
        "{title}: {n} points from {from} to {to}, from {min} to {max}. Drag to zoom, double-click to reset."),
    "chart_toggle_series": _s("Afficher ou masquer cette série", "Show or hide this series"),
    "chart_range_1m": _s("1M", "1M"),
    "chart_range_3m": _s("3M", "3M"),
    "chart_range_6m": _s("6M", "6M"),
    "chart_range_1y": _s("1A", "1Y"),
    "chart_range_5y": _s("5A", "5Y"),
    "chart_range_all": _s("Tout", "All"),
    "chart_range_max": _s("Max", "Max"),
    "chart_range_ytd": _s("YTD", "YTD"),
    "chart_mode": _s("Affichage", "Display"),
    "chart_mode_line": _s("Courbe", "Line"),
    "chart_mode_candle": _s("Bougies", "Candles"),
    "chart_volume": _s("Vol.", "Vol."),
    # tableau équivalent, points épinglés et mesure (AF18, AF23, AF24)
    "chart_table": _s("Tableau des données", "Data table"),
    "chart_table_cap": _s("Les {n} dernières lignes sur {total} ; le CSV les contient toutes.", "Last {n} of {total} rows; the CSV has them all."),
    "chart_date": _s("Date", "Date"),
    "chart_value": _s("Valeur", "Value"),
    "chart_ohlc_open": _s("Ouverture", "Open"),
    "chart_ohlc_high": _s("Plus haut", "High"),
    "chart_ohlc_low": _s("Plus bas", "Low"),
    "chart_span_days": _s("{n} j", "{n} d"),
    "chart_span_months": _s("{n} mois", "{n} months"),
    "chart_span_years": _s("{n} ans", "{n} years"),
    "chart_per_year": _s("{v} par an", "{v} per year"),
    "chart_points": _s("pt", "pt"),
}

CHART_JS_KEYS: tuple[str, ...] = tuple(CHART_STRINGS)
