# ADR 0055 — Inférence et probabilités : des outils gardés, aucune règle changée

Date : 2026-12-27. Statut : proposée (PR à fusionner par Léon). Mesures : `docs/research/quant-1-inference-2026-12-26.md` et
`docs/research/quant-2-probabilites-2026-12-26.md`.

**Chiffres provisoires** : les deux lots ont été mesurés avant le filtre d'alignement de la PR 257 (séries FRED et colonnes hors univers),
fusionnée le 27/12/2026. Ils restent à recalculer avec ce filtre. Le biais des AUC de direction en l'absence de signal est aussi en cours de mesure :
aucune AUC citée ici ne prouve à elle seule un signal.

## Constat

- **Champions testables.** Le test à lissage fixe (« fixed-b », VS6) juge 3 633 champions sur 3 636, contre 3 269 aujourd'hui. La liste finale
  bouge peu : 7 cibles retenues avant, 7 après, dont 5 communes.
- **Duels.** Le même test ferait passer les victoires de 14 à 48 sur 770, quand le hasard en donne environ 38.
- **Relecture répétée.** Relire un test sans correction donne 14 à 17 % de fausses alertes ; les bornes d'O'Brien et Fleming, environ 4 %.
- **Blocs.** Un bloc de `max(h, 5)` est trop court dès h = 5 : le test SPA rejette dans 12 % des cas au lieu de 5.
- **P(hausse) enregistrées.** Leur Brier (0,2564, 0,2678 et 0,2974 à 1, 5 et 20 jours) est pire que celui de la fréquence des hausses (environ 0,250).
  Un recalibrage de Platt après coup les ramène à cette fréquence, sans la battre utilement.
- Un seul des 350 modèles mesurés utilise la température, le calibrage par défaut actuel : la mesure ne décrit pas les modèles à venir.

## Décision

1. Les règles en place restent : juge des champions, duel, calibrage par défaut, seuils des fonds (ADR 0023, 0036, 0042, 0046).
2. Gardés comme outils de mesure, sans aucun appel depuis l'application :
   - `validation/small_sample.py` : tests à lissage fixe (VS6), équivalence (VS16), taille d'échantillon effective (VS23) ;
   - `validation/multiplicity.py` : Romano et Wolf (VS2), décote du Sharpe (VS8), Benjamini-Hochberg (BH) pondéré (VS11), O'Brien et Fleming (VS17),
     AUC en panel (VS18), étiquettes témoins (VS25) ;
   - `models/calib_binary.py` et `models/calib_grouped.py` : Platt, et Platt par groupe (PC7) ;
   - `validation/score_corp.py` (PC1, PC2), `score_pit.py` (PC22), `score_weighted.py` (PC23, PC25) ;
   - `validation/conformal_online.py` (PC19, PC21) et `conformal_cqr.py` (PC20).
3. Tout branchement attend le recalcul et une décision de Léon, un par un, option éteinte. Les candidats sont dans les deux rapports.
4. Avant de brancher un calibrage : refaire la mesure sur des modèles calibrés par température, et revoir les seuils des fonds.

## Rejeté

- **Duel à lissage fixe** : les victoires en plus sont au niveau du hasard.
- **Sans fait nouveau, ne pas reproposer** : poids de combinaison ajustés ou en ligne, mélange logarithmique, correction de Saerens,
  calibrage glissant ou par régime.
- Le code retiré se relit aux commits `8e4f3a73` (lot 1) et `592d1bb1` (lot 2).

## Conséquences

- Aucun champion, aucune probabilité affichée et aucun fonds ne change.
- Si le recalcul renverse une conclusion, cet ADR est complété ou remplacé.
- Les AUC de 0,80 à 0,998 vues à 1 jour sur DGS2, DGS10, DGS30 et EURUSD=X viennent d'une fuite d'alignement
  (`docs/research/fuite-taux-eurusd-2026-12-27.md`) : ces modèles sont à écarter du recalcul.
