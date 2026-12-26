# ADR 0063 — 25 familles de variables mesurées, aucune gardée

Date : 2026-12-26. Statut : proposée (Léon décide). Chiffres et protocole : [`docs/research/quant-3-variables-2026-12-26.md`](../research/quant-3-variables-2026-12-26.md).

## Contexte

Le lot 3 des 200 idées quant propose 25 familles de variables (`FE1` à `FE25`). Chacune a été codée, testée contre la fuite, puis mesurée sur 12 cibles et deux
horizons (5 et 20 séances), hors échantillon de 2010 à septembre 2025, avec un protocole commité avant la première mesure.

## Décision

1. **Gardé : rien.** Aucun gain d'AUC ne résiste à la correction pour 25 essais (plus petite p de Holm : 0,66).
2. **Sans avantage : les 25 codes.** Leur code n'entre pas dans `features/` ; il reste dans l'historique au commit `a4daa84f81`.
3. **À brancher : rien.** Le registre des familles, le cache et la purge du CPCV ne changent pas.

## Conséquences

- Aucun run, champion, signal ou fonds ne change.
- Ne pas reproposer ces familles pour la direction à 5 ou 20 séances sans élément nouveau. `FE14` et `FE24`, les deux meilleures, ne pourraient être rejugées que
  sur d'autres cibles que ces 12, en les comptant comme deux essais : les reprendre ici reviendrait à choisir sur le résultat.
- La mesure ne détecte bien que des gains d'environ 0,009 d'AUC. « Sans avantage » veut dire « pas de preuve d'un gain », pas « preuve de l'absence d'un gain ».
