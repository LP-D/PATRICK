# ADR 0058 — Toute méthode d'allocation passe par le juge commun avant d'être proposée

Date : 2026-12-27. Statut : proposée (PR à fusionner par Léon). Mesures : `docs/research/quant-7-allocation-2026-12-26.md`.

## Constat

- Aucune des 12 méthodes d'optimisation essayées ne bat la répartition égale (1/N) hors échantillon, après frais et impôts.
- Pénaliser la rotation (AL10) fait gagner sur les frais et les impôts évités, pas sur le Sharpe (entre −0,01 et +0,01).
- Bilan des 25 idées : 11 gardées, 10 sans avantage, 3 écartées, 1 déjà en place (AL19, `projection.monthly_needed`).

## Décision

1. Une nouvelle méthode d'allocation passe par `placements/oos_judge.judge` avant d'être proposée. Elle est comparée à 1/N et à la parité de risque
   hiérarchique (HRP) sur les mêmes mois, avec frais et impôts, intervalles par blocs et correction de Holm.
2. Gardés, sans appel depuis l'application, dans `placements/` : bandes de composition (AL6), juge (AL8), pénalité de rotation (AL10), règles de
   rééquilibrage (AL11), versement sans vente (AL12), placement entre enveloppes (AL13), retraits à garde-fous (AL18).
3. Gardés de même dans `wealth/` : courbe de Svensson (AL20, `rates_curve.py`) ; portage et roulement (AL23), sensibilités par maturité (AL24) et
   table de défaut (AL25) dans `rates_bond.py`.
4. Les taux d'impôt se lisent dans `placements/envelopes.py`, sans copie.

## Rejeté

- AL1 à AL5, AL7, AL9, AL14 à AL17, AL21 et AL22 : sans avantage ou écartées. Le code se relit au commit `b20ebbd3`.

## Conséquences

- Aucun écran, aucun fonds et aucune répartition proposée ne change.
- Une méthode qui ne bat ni 1/N ni HRP au juge peut rester comme outil, mais ne se présente pas comme un gain.
