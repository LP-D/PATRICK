# ADR 0057 — VaR filtrée au GARCH sur 1 000 jours ; outils de risque et de volatilité gardés sans branchement

Date : 2026-12-27. Statut : point 1 accepté (décision de Léon du 27/12/2026, déjà dans `main`) ; le reste proposé (PR à fusionner par Léon).
Mesures : `docs/research/quant-6-risque-2026-12-26.md` et `docs/research/quant-5-volatilite-2026-12-26.md`.

## Constat

- **VaR.** Filtrée au GARCH, la VaR à 95 % a un meilleur score sur 1 000 jours que sur 250 : écart de −0,031, p corrigée (Holm) sous 0,001.
- **Volatilité.** Une combinaison apprise de quatre prévisions bat le modèle HAR seul : QLIKE −4,4 % sur le panel (13 actifs sur 14) et −2,0 % sur
  30 autres actifs (28 sur 30). Les modèles lourds font 4 à 21 % moins bien que le HAR.

## Décision

1. **Seul changement visible des huit lots.** Page Risque, bloc « VaR selon la volatilité du moment » : la VaR filtrée au GARCH lit 1 000 jours
   (`analysis/risk_models.var_models`). Il faut 1 750 jours d'historique commun : 500 pour le GARCH, 1 000 pour la fenêtre, 250 à juger.
   En dessous, la fenêtre reste de 250 jours ; sous 850 jours, seule la version EWMA s'affiche.
2. La VaR principale de la page reste la VaR historique simple.
3. Outils de risque gardés, sans appel depuis l'application, dans `analysis/` :
   - `risk_backtests.py` : score joint VaR et perte moyenne (RM5), quantile dynamique (RM6), écart entre modèles (RM25) ;
   - `risk_scenarios.py` : stress inversé (RM14) ; `risk_covariance.py` : risque de change (RM23) et groupes d'exposition (RM24) ;
   - `risk_drawdowns.py` : probabilité de ne pas avoir récupéré (RM19), avec la réserve écrite dans le rapport.
4. Outils de volatilité et de séries temporelles gardés, sans appel depuis l'application, dans `econometrics/` : `vol_combination.py` (VO9, VO10),
   `realized_measures.py`, `har_extended.py` (dont VO12), `variance_premium.py` (VO13), `option_smile.py` (VO15, VO16), `local_projections.py`
   (VO17), `spillovers.py` (VO19, VO20), `bubbles.py` (VO21), `threshold_coint.py` (VO23).
5. Remplacer le HAR par la combinaison demande une décision de Léon, option éteinte. Un indice de contagion s'affiche toujours avec
   son plancher de bruit.

## Rejeté

- Les 18 autres idées du lot 6 (commit `7037730c`) et les modèles de volatilité lourds du lot 5 (commit `61d5b63c`) : pas d'avantage, ou écartés.
- Afficher le sourire de volatilité : aucune source de chaînes d'options.

## Conséquences

- Un portefeuille d'au moins 1 750 jours d'historique commun voit sa VaR filtrée changer ; les autres, non.
- À revoir si le portefeuille dépasse une centaine de lignes (RM20, RM21) ou après une nouvelle crise (RM15).
