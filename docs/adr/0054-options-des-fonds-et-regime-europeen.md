# ADR 0054 — Régime européen et trois options des fonds, éteintes par défaut

Date : 2026-12-26. Statut : proposée. Code : `fund/regime.py`, `fund/autopilot.py`, `fund/systematic.py`, `fund/signal_score.py`,
`fund/risk_parity.py`, `fund/spread_log.py`. Tests : `tests/fund/test_fund_options.py`, `tests/fund/test_spread_log.py`.
Mesure : [options des fonds](../research/options-des-fonds-2026-12-26.md).

## Décision

1. **Régime européen (QT6), affiché en contexte.** Yahoo ne sert aucun indice de volatilité européen (`^V2TX`, `^VSTOXX`, `^VDAX`, `^V1X.DE`,
   `^VCAC` introuvables le 26/12/2026). La volatilité réalisée de l'EURO STOXX 50 sur 20 séances prend la place du VIX, avec les mêmes seuils, et
   la page le dit.
2. **`stress_exposure` (QT7, 1 = éteinte).** En tension ou extrême, les tailles sont multipliées par ce facteur. La sélection ne change pas, les
   positions ouvertes vont à leur échéance. PEA : régime européen ; CTO : VIX et S&P 500. Régime inconnu : exposition pleine.
3. **`no_trade_multiple` (QT8, 0 = éteinte).** Un signal n'ouvre, ne ferme ni ne retourne une position que si son gain attendu paie ce nombre
   d'allers-retours. Le seuil de conviction est figé dans la règle à sa création, car le plan d'une règle se rejoue depuis le début à chaque
   cycle : un seuil mobile réécrirait le passé. Un signal faible de même sens renouvelle toujours la position, sans ordre.
4. **`weighting = "risk_parity_signed"` (QT9).** La parité de risque prend le sens du dernier signal de chaque cible.
5. **Solveur de la parité de risque remplacé.** L'ancien ne convergeait pas avec des corrélations négatives.
6. **Relevé quotidien des écarts achat-vente (QT10)** dans `~/.patrick/spread_history.csv`, sans table ni migration. Les médianes de
   `fund/fees.py` ne changent pas. Un cours de plus d'une heure est écarté (Yahoo dit l'or et le pétrole « en séance » marché fermé),
   de même qu'une fourchette achat-vente qui n'entoure pas le dernier cours à 5 pb près, ou plus large que 20 fois la médiane du modèle :
   le 28/12/2026, en séance, Yahoo servait des fourchettes figées pour New York et les devises, et aucune pour Paris. Les
   classes `cfd_index` (un indice n'a pas de carnet d'ordres) et `cfd_crypto` (Yahoo n'en donne pas l'écart) restent sans mesure.

Les options éteintes n'apparaissent ni dans les réglages enregistrés, ni dans les règles, ni dans l'historique des réglages.

## Conséquences

- Aucun fonds existant ne change : aucun n'utilise ces options ni la parité de risque.
- `patrick simulate-portfolio --allocation erc` utilise le même solveur : ses poids changent quand des cibles sont corrélées négativement.
- La mesure conseille de laisser QT7 et QT9 éteintes. QT8 à un aller-retour peut s'essayer sur un fonds de test.
- Les options se règlent par l'API (`PUT /api/fund/strategies/<id>/autopilot`) et, depuis le 01/01/2027, dans le formulaire du pilote sur `/fonds`.
