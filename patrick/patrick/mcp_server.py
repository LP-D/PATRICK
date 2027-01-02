"""Serveur MCP en lecture seule : un assistant compatible (Claude Desktop, Claude Code…) interroge l'application PATRICK qui tourne sur ce PC.

    pip install -e ".[mcp]"        puis        patrick mcp        (lancé par l'assistant, échanges par l'entrée et la sortie standard)

- Lecture seule : chaque outil appelle UNE route GET écrite ici. Aucun outil ne prend d'adresse libre, ne lance de calcul long ni n'écrit.
- Le patrimoine, les fonds, le risque du portefeuille, les décisions personnelles et les réglages ne sont exposés par aucun outil. Ce que lit
  l'assistant part chez son fournisseur : la règle est donc une liste fermée d'outils, pas une option à décocher.
- Les longues séries sont abrégées (`shorten`) : un graphique de 5 000 points n'apprend rien de plus à un modèle de langue."""
from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import quote

from pydantic import Field

from patrick.client import PatrickClient

MAX_ITEMS = 40
EXCLUDED = ("/api/wealth", "/api/decisions", "/api/fund", "/api/risque", "/api/settings", "/api/app", "/api/export", "/api/earnings")
INSTRUCTIONS = (
    "Lecture seule de PATRICK, une application locale de recherche sur séries financières. Aucun avantage directionnel n'y est prouvé : ne présente jamais un "
    "signal ou un ratio comme un conseil d'achat ou de vente, et cite toujours l'effectif et l'incertitude quand ils sont donnés. Commence par "
    "patrick_list_runs pour trouver un identifiant de run. Le patrimoine de l'utilisateur n'est pas accessible.")

RunId = Annotated[str, Field(description="Identifiant de run rendu par patrick_list_runs", min_length=1, max_length=200)]
Target = Annotated[str, Field(description="Symbole Yahoo ou FRED, par exemple ^GSPC, AAPL, GC=F", min_length=1, max_length=40)]


def shorten(value: Any, keep: int = MAX_ITEMS) -> Any:
    """Copie de `value` où toute liste de plus de `keep` éléments est réduite à ses extrémités, avec le nombre d'éléments omis."""
    if isinstance(value, dict):
        return {k: shorten(v, keep) for k, v in value.items()}
    if isinstance(value, list):
        if len(value) > keep:
            half = keep // 2
            return [*(shorten(v, keep) for v in value[:half]), f"… {len(value) - 2 * half} éléments omis …", *(shorten(v, keep) for v in value[-half:])]
        return [shorten(v, keep) for v in value]
    return value


def build(client: PatrickClient | None = None):
    """Le serveur et ses outils ; `client` remplaçable dans les tests."""
    import requests
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.types import ToolAnnotations

    pc = client or PatrickClient()
    server = MCPServer("patrick_mcp", instructions=INSTRUCTIONS, log_level="WARNING")

    def fetch(path: str, **params) -> Any:
        if path.startswith(EXCLUDED):
            raise ToolError("Données personnelles : jamais lues par ce serveur.")
        try:
            return pc.json(path, **params)
        except requests.ConnectionError:
            raise ToolError(f"PATRICK ne répond pas à {pc.base_url}. Ouvre l'application (ou `patrick serve`), ou règle PATRICK_URL.") from None
        except requests.HTTPError as exc:
            raise ToolError(f"PATRICK a refusé la demande (HTTP {exc.response.status_code}) : {exc.response.text[:300]}") from None

    def read(path: str, **params) -> dict:
        return {"data": shorten(fetch(path, **params))}

    def tool(title: str):
        return server.tool(annotations=ToolAnnotations(title=title, readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False))

    @tool("Entraînements")
    def patrick_list_runs(target: Target | None = None, horizon: Annotated[int | None, Field(description="Horizon en séances", ge=1, le=260)] = None,
                          limit: Annotated[int, Field(description="Nombre de runs, les plus récents d'abord", ge=1, le=40)] = 20) -> dict:
        """Entraînements enregistrés : identifiant, cible, horizon, algorithme retenu, état et dates."""
        return read("/api/runs", target=target, horizon=horizon, limit=limit)

    @tool("Essais d'un run")
    def patrick_get_run_trials(run_id: RunId) -> dict:
        """Les configurations essayées par un run et leurs mesures. Plus il y en a, plus la meilleure doit au hasard."""
        return read(f"/api/runs/{quote(run_id, safe='')}/trials")

    @tool("Analyse d'un run")
    def patrick_get_run_analysis(run_id: RunId, section: Annotated[str, Field(description="Section d'analyse, par exemple overview, calibration ou significance ; une section inconnue rend la liste", pattern=r"^[a-z0-9_]+$")]) -> dict:
        """Une section de l'analyse statistique d'un run (validation, calibration, holdout, significativité…)."""
        from patrick.analysis.registry import SECTIONS
        if section not in SECTIONS:
            raise ToolError(f"Section inconnue. Sections : {', '.join(sorted(SECTIONS))}")
        return read(f"/api/runs/{quote(run_id, safe='')}/analysis/{section}")

    @tool("Hypothèses")
    def patrick_list_hypotheses() -> dict:
        """Hypothèses de recherche écrites avant leur test, et leur issue."""
        return read("/api/hypotheses")

    @tool("Journal des prédictions")
    def patrick_get_prediction_journal() -> dict:
        """Bilan du journal figé des prédictions en direct : effectifs, justesse par cible et horizon, écarts d'intégrité."""
        return read("/api/journal/overview")

    @tool("Fiabilité en direct")
    def patrick_get_live_reliability(target: Target, horizon: Annotated[int, Field(description="Horizon en séances", ge=1, le=260)]) -> dict:
        """Justesse des prédictions en direct d'une cible à un horizon, une fois l'issue connue."""
        return read("/api/predictions/reliability", target=target, horizon=horizon)

    @tool("Dérive des modèles")
    def patrick_get_drift() -> dict:
        """Cibles dont les données ou la justesse ont dérivé depuis l'entraînement, et la mesure qui le dit."""
        return read("/api/derive/overview")

    @tool("Garde-fous")
    def patrick_get_guardrails() -> dict:
        """Nombre d'essais cumulés, lectures du holdout et autres garde-fous statistiques du projet."""
        return read("/api/garde-fous/summary")

    @tool("État des marchés")
    def patrick_get_market_state() -> dict:
        """Régime de volatilité (calme ou tendu) des grands indices. Décrit le présent, ne prévoit pas la direction."""
        return read("/api/market-state")

    @tool("Futures VIX")
    def patrick_get_vix_curve() -> dict:
        """Courbe des contrats à terme sur le VIX, portage et part des séances en contango."""
        return read("/api/volatilite/curve")

    @tool("Volatilité annoncée et réalisée")
    def patrick_get_volatility_premium(symbol: Annotated[str, Field(description="^GSPC, ^NDX, GC=F ou un autre actif doté d'un indice de volatilité", max_length=20)] = "^GSPC") -> dict:
        """Volatilité implicite contre volatilité réalisée ensuite, et bilan d'un vendeur de variance."""
        return read("/api/volatilite/premium", symbol=symbol)

    @tool("Options archivées")
    def patrick_list_option_archive() -> dict:
        """Titres dont les chaînes d'options sont archivées sur ce PC, et leurs séances. L'historique commence au jour de la première archive."""
        return read("/api/volatilite/archive")

    @tool("Volatilité des options par échéance")
    def patrick_get_option_term(symbol: Target, session: Annotated[str, Field(description="Séance AAAA-MM-JJ rendue par patrick_list_option_archive", pattern=r"^\d{4}-\d{2}-\d{2}$")]) -> dict:
        """Volatilité implicite à la monnaie, mouvement d'un écart-type et écart baisse − hausse, par échéance, pour une séance archivée."""
        return read("/api/volatilite/term", symbol=symbol, session=session)

    @tool("Volatilité des options dans le temps")
    def patrick_get_option_history(symbol: Target) -> dict:
        """Volatilité implicite à 30 jours et écart baisse − hausse d'un titre, une ligne par séance archivée."""
        return read("/api/volatilite/history", symbol=symbol)

    @tool("Prix d'une option")
    def patrick_price_option(kind: Annotated[str, Field(description="C (achat) ou P (vente)", pattern="^[CP]$")], spot: Annotated[float, Field(gt=0)],
                             strike: Annotated[float, Field(gt=0)], days: Annotated[float, Field(description="Jours avant l'échéance", gt=0, le=3650)],
                             sigma: Annotated[float, Field(description="Volatilité annuelle, 0.2 pour 20 %", gt=0, le=5)],
                             rate: Annotated[float, Field(description="Taux annuel, 0.02 pour 2 %", ge=-0.1, le=0.5)] = 0.0) -> dict:
        """Prix et sensibilités (delta, gamma, véga, thêta, rhô) d'une option européenne, modèle de Black-Scholes-Merton."""
        return read("/api/volatilite/option", kind=kind, spot=spot, strike=strike, days=days, sigma=sigma, rate=rate)

    @tool("Comptes d'une société à une date")
    def patrick_get_company_accounts(symbol: Target, day: Annotated[str, Field(description="Date AAAA-MM-JJ : seuls les comptes connus ce jour-là servent", pattern=r"^\d{4}-\d{2}-\d{2}$")]) -> dict:
        """Ratios d'une société américaine tels qu'ils étaient connus un jour donné (dépôts à la SEC)."""
        table = fetch("/api/fondamentaux/table", day=day)
        row = next((r for r in table["rows"] if r["symbol"] == symbol), None)
        if row is None:
            raise ToolError(f"Aucun compte connu pour {symbol} à cette date. {table['n_loaded']} sociétés sont sur ce PC ; le téléchargement se lance depuis la page /fondamentaux.")
        return {"data": row}

    @tool("Dictionnaire")
    def patrick_search_dictionary(query: Annotated[str, Field(description="Terme financier ou statistique", min_length=2, max_length=100)]) -> dict:
        """Définition d'un terme dans le dictionnaire du projet."""
        return read("/api/dictionary/search", q=query)

    return server


def main() -> None:
    build().run("stdio")
