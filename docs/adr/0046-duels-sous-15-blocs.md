# ADR 0046 — Duels sous 15 blocs (h20, h30) : pas de victoire à l'AUC seule, holdout allongé

Date : 2026-12-18. Statut : acceptée (Léon, 18/12/2026 : oui aux trois décisions). Code : `pipeline/champion_duel.py`
(`untestable_gate`, `RULE_UNTESTABLE`), `config/defaults.py` (`HOLDOUT_MONTHS_BY_HORIZON`, `required_holdout_months`),
`pipeline/engine.py` (`_effective_holdout_months`, `_apply_effective_holdout`). Tests : `tests/pipeline/test_champion_duel.py`,
`tests/pipeline/test_effective_holdout.py`. Mesures : `patrick/scripts/mesure_holdout_horizons.py` (lecture seule, sections 4 et 5).
Suite de l'ADR 0045, qui définit les termes holdout, plis, bloc indépendant et seuil de 15 blocs.

## Contexte

Depuis le 11/12/2026 (C27, ADR 0038), un challenger plus haut sur l'AUC ne prend le titre que si le test de DeLong dit que
l'écart dépasse le hasard. Mais sous 15 blocs indépendants, DeLong n'est pas calculé (`forecast_tests.MIN_BLOCKS`), et
`champion_duel.delong_gate` renvoie alors la règle d'avant : une AUC strictement plus haute suffit. Le perdant est archivé puis
élagué (`champions.prune_run`) : ses essais et ses prédictions sont supprimés, seule une fiche descriptive reste. **Un titre perdu
à pile ou face est une suppression irréversible.**

### Mesures du 18/12/2026

Base réelle, lecture seule. Duels à deux côtés du 21/11 au 18/12, classés par la taille du holdout du challenger (registre
`holdout_access`).

| Horizon | Holdouts sous 15 blocs (15 mois) | Blocs (médiane) | Challenger gagne à l'AUC : sous / au-dessus | Champion garde : sous / au-dessus | Diebold-Mariano avec p-value |
|---:|---:|---:|---:|---:|---:|
| 20 | 24 % | 15,3 | 3 / 46 | 7 / 96 | 316 |
| 30 | **100 %** | 9,8 | **45 / 0** | 97 / 0 | 1 (DM 0/1), 0 sur 81 (Brier) |

- **h20 est juste au bord.** Il faut 300 lignes (15 × 20) ; un holdout de 15 mois en a 296 à 306. Les 10 duels sous le seuil
  avaient 14,2 à 14,8 blocs.
- **h30 n'atteint jamais le seuil** : il faudrait 450 lignes, le holdout en a environ 294. Diebold-Mariano n'y est pas calculé
  non plus : h30 n'apporte presque rien à la famille BH, comme h252.
- **Victoires à l'AUC seule depuis C27 (11/12).** C27 n'a rien changé sous le seuil. Neuf titres ont changé ainsi, et à chaque
  fois l'ancien champion a été élagué :

  | Date | Cible | h | Blocs | AUC challenger | AUC champion | Même écart ou plus à talent égal |
  |---|---|---:|---:|---:|---:|---:|
  | 14/12 | RXL.PA | 30 | 9,6 | 0,48 | 0,44 | 44 % |
  | 15/12 | FXI | 30 | 9,5 | 0,80 | 0,57 | 15 % |
  | 15/12 | HE=F | 30 | 9,5 | 0,70 | 0,36 | 5,1 % |
  | 15/12 | EURJPY=X | 30 | 9,8 | 0,72 | 0,50 | 15 % |
  | 15/12 | HE=F | 20 | 14,8 | 0,56 | 0,40 | 15 % |
  | 15/12 | XLE | 20 | 14,8 | 0,62 | 0,50 | 23 % |
  | 16/12 | SGD=X | 30 | 9,8 | 0,68 | 0,47 | 17 % |
  | 16/12 | CC=F | 30 | 9,5 | 0,71 | 0,51 | 17 % |
  | 16/12 | CC=F | 20 | 14,8 | 0,69 | 0,46 | 8,3 % |

  Les deux autres victoires du challenger depuis le 11/12 (000660.KS à h20 et à h30) sont des remplacements sans comparaison :
  le champion datait d'avant une correction d'alignement (ADR 0043).
- **Aucun de ces écarts ne dépasse le hasard.** Simulation de deux modèles de même talent, avec le tirage de la mesure A24
  (`validation/duel_noise.py`). Elle suppose des lignes indépendantes, alors que le bruit réel est plus grand : ces seuils sont
  des bornes basses.

  | Lignes indépendantes | Challenger devant | Écart gagnant médian | Seuil unilatéral à 5 % |
  |---:|---:|---:|---:|
  | 10 (≈ holdout h30) | 48 % | 0,16 | 0,37 |
  | 15 (≈ holdout h20) | 48 % | 0,11 | 0,28 |
  | 30 | 50 % | 0,07 | 0,19 |

  La dernière colonne du tableau des victoires donne la part des tirages (20 000, 10 lignes à h30, 15 à h20) où l'écart est
  au moins aussi grand. Aucune victoire ne passe sous 5 %, la plus proche étant HE=F à h30 (5,1 %). Là où DeLong est calculable
  (h1 à h15), 4 avances du challenger seulement étaient significatives sur environ 178 duels enregistrés avec DeLong, soit environ 2 %.
  C'est moins que les 4 à 5 % attendus à talent égal (A24).
- **Une ombre ne mûrit pas à ces horizons.** Une ombre (I35) ne prend le titre qu'après 30 appels réels indépendants, un tous
  les h jours (`champions.SHADOW_MIN_INDEPENDENT`), plus h jours pour que le dernier soit jugé : environ 620 séances (2,5 ans)
  à h20, 930 (3,7 ans) à h30. Or il n'y a qu'une ombre par cellule : la précédente est élaguée dès qu'un nouveau duel en
  garde une, et une cellule h20 ou h30 est rejugée tous les 6 jours en médiane.
- **La garde réelle est lente.** `live_record.failing` demande au moins 20 jugements et un écart au hasard sous -1,645, avec
  une variance multipliée par h. Un champion h30 qui ne trouve la bonne direction qu'une fois sur trois n'est écarté qu'après
  environ 730 jugements quotidiens, soit environ 2,9 ans (environ 490 jugements, soit 1,9 an, à h20).
- **Usage.** 466 champions h20 et 353 champions h30. Les règles de fonds qui ont suivi ces horizons (75 à h20, 30 à h30) sont
  toutes retirées : aucune n'est active. h20 compte dans la famille BH (316 p-values), h30 presque pas.

## Options chiffrées

| Option | Effet | Coût |
|---|---|---|
| a. Pas de victoire à l'AUC seule sous 15 blocs | Quand le duel se joue sur l'AUC et que le holdout a moins de 15 blocs, l'avance du challenger compte comme « dans le bruit » (chemin C27) : le titulaire garde le titre, le challenger reste en ombre s'il y est éligible. Les 9 victoires listées plus haut auraient laissé le titre ; depuis le 21/11, 45 victoires à h30 et 3 à h20. Plus aucun élagage décidé à pile ou face. | Quelques lignes dans `champion_duel` (`delong_gate` ou `_judge`) : distinguer « trop peu de blocs » de « pas de P(hausse) ou de dates », plus un test. Revers : à h30, le titre est gelé, car une ombre n'y mûrit pas et la garde réelle met 2 à 3 ans. Un profil à 12 mois de holdout (environ 12 blocs à h20) ne peut plus gagner à h20. |
| b1. Holdout de 18 mois pour h20 | Mesuré sur les 67 runs h20 à 18 mois : 18,6 blocs en médiane, 1 % sous le seuil, DM calculable à 99 %. La projection depuis les runs à 15 mois (21,7 lignes par mois) donne la même chose. Le conseiller relance déjà certains runs à 18 mois (`retrain_advisor`). | `n_wf` est calculé une fois par lot, et les lots mêlent les horizons : tous les horizons d'un lot qui contient h20 perdent 3 mois de walk-forward (environ 1 % d'un historique depuis 2000). Sinon, il faut un `n_wf` par horizon dans le moteur. |
| b2. Holdout de 24 mois pour h30 | 18 mois ne suffisent pas : 12,0 blocs, 100 % sous le seuil (mesuré sur 60 runs). 21 mois : 14,3 blocs. 24 mois (le maximum du schéma) : 16,5 blocs en médiane, 1 % sous le seuil, DM calculable à 99 % (projection, 22,3 lignes par mois). DeLong redevient décisif. Avec un taux de 4 %, la plupart des avances restent « dans le bruit », mais un modèle vraiment meilleur peut gagner, et h30 entre dans la famille BH. | Même mécanique de lot : tous les horizons d'un lot qui contient h30 perdent 9 mois de walk-forward (environ 195 séances, 3 % depuis 2000), et la sélection s'arrête 2 ans avant la fin des données. Les horizons courts du lot gagnent un holdout plus long, donc plus de puissance. |
| c. h30 descriptif (grille de l'ADR 0045) | Famille BH, fonds et `/portfolio` inchangés (1 p-value, aucune règle active, horizons 1 à 10 par défaut). | Écartée : h30 a 127 blocs dans les plis et environ 210 sur tout l'historique. Il est testable, seul son holdout est trop court. |
| d. Statu quo | Pile ou face avec élagage : 45 titres h30 changés en 4 semaines. | Rien à coder. |

## Proposition

1. **Pas de victoire à l'AUC seule sous 15 blocs** (option a), à tous les horizons. C'est la suite logique de C27 : une victoire
   qu'on ne peut pas montrer significative ne prend pas le titre. Les règles qui ne comparent pas restent : champion suspect,
   muet, d'avant une correction d'alignement, ou nettement sous le hasard en réel.
2. **Holdout choisi d'après l'horizon le plus long du lot**, descriptifs exclus (options b1 et b2) :
   - 15 mois jusqu'à h15, comme aujourd'hui ;
   - 18 mois si le lot contient h20 ;
   - 24 mois s'il contient h30.

   Une valeur de profil plus haute est gardée. Une valeur plus basse (profils à 12 mois) est relevée pour ces lots.
   - **Implémentation.** La valeur effective est
     `max(validation.holdout_months, mois requis par l'horizon le plus long)` (`engine._effective_holdout_months`). Elle
     s'applique une seule fois, en tout début de lot, en réécrivant `config.validation.holdout_months`
     (`engine._apply_effective_holdout`), pour un run neuf en walk-forward seulement : une reprise rejoue la durée enregistrée, et
     la CPCV n'a pas de holdout terminal.
     - Elle précède `alignment.decide` et la création des runs, qui enregistre `config_json`. L'alignement est donc décidé avec la
       vraie frontière du holdout, et la configuration enregistrée dit la durée réellement utilisée.
     - Le journal du run l'indique : `[HOLDOUT] 15 -> 24 months ...`.
   - **Historique court.** Avec 24 mois et `min_train_frac = 0,4`, une cible de moins d'environ 3,3 ans d'historique tomberait
     dans la branche « holdout désactivé » de `_walk_forward_span`, et ses duels ne seraient plus joués. Le code garde donc la
     plus longue durée qui laisse un holdout, sans descendre sous la valeur configurée. Mesuré le 18/12 sur l'index du cache
     (historique de la cible, l'ingestion coupant avant sa première valeur) : seules trois séries FRED (BAMLC0A0CM, BAMLC0A4CBBB,
     BAMLH0A0HYM2, 3,0 ans) sont concernées, et aucune n'a de run h20 ou h30.
   - **Lien avec l'ADR 0045.** « Descriptifs exclus » suppose que h252 devient descriptif. Sinon, un lot qui contient h252 reste
     plafonné à 24 mois, le maximum du schéma, ce qui ne suffit pas à h252 (1 bloc). La règle 1 gèle alors ses titres : c'est
     l'option D de l'ADR 0045 sous un autre nom.
3. **Les champions en place ne changent pas.** Les 45 titres h30 changés à pile ou face restent, car leurs prédécesseurs sont
   élagués. Le prochain duel de chaque cellule se joue sous la nouvelle règle.

## Décisions de Léon (18/12/2026)

1. Règle « pas de victoire à l'AUC seule sous 15 blocs » : oui.
2. Holdout de 18 mois pour un lot qui contient h20 : oui.
3. Holdout de 24 mois pour un lot qui contient h30 : oui.

## Ce que fait le code

- **Règle 1.** Quand le challenger gagne sur l'AUC et que le holdout commun compte moins de `MIN_BLOCKS` blocs (lignes communes
  de `delong_record` divisées par h), `untestable_gate` rend une porte non significative (`testable: False`, nombre de blocs).
  Le titulaire garde le titre (décision `champion_wins`, drapeau `untestable`, règle `RULE_UNTESTABLE` dans l'archive), et le
  challenger est gardé en ombre s'il y est éligible, comme pour une victoire dans le bruit (C27).
  - Restent inchangés : la règle « nettement sous le hasard en réel », les remplacements sans comparaison, et la règle d'avant
    quand aucun test n'est enregistré (pas de P(hausse) ou de dates) ou quand le test n'a pas de p-value avec 15 blocs ou plus
    (variance nulle).
  - Le réglage machine `duel_delong_alpha` à 0 lève aussi cette règle.
- **Règles 2 et 3.** `HOLDOUT_MONTHS_BY_HORIZON = ((30, 24), (20, 18))`, appliquée par `_apply_effective_holdout` (voir plus
  haut). Un lot qui contient h252, non descriptif tant que l'ADR 0045 n'est pas décidée, prend aussi 24 mois. Si h252 devient
  descriptif (`DESCRIPTIVE_HORIZONS`), il sort du calcul sans autre changement.

## Conséquences

- À h20 et h30, un titre ne change plus que sur un écart significatif (DeLong sur 15 blocs ou plus) ou par une règle sans
  comparaison. À h252, tous les titres sont gelés par la règle 1 (2 blocs au plus avec 24 mois), en attendant l'ADR 0045.
- Les lots qui contiennent h20 ou h30 réservent 3 ou 9 mois de plus au holdout, pour tous leurs horizons. Le golden master ne
  change pas : son lot n'a que h3 et h5.
- **Avantage au titulaire.** Quand un lot à 24 mois juge une cellule dont le champion vient d'un lot à 15 mois, les 9 premiers
  mois du holdout étaient dans le walk-forward du champion : sa configuration a été choisie en partie sur eux. Le biais joue pour
  le titulaire (les titres changent moins), jamais pour le challenger. Il touche le premier duel de chaque cellule h20 ou h30
  après le changement, et les cellules h1 à h15 jugées tantôt dans un lot à 15 mois, tantôt dans un lot avec h30.
- h30 obtient des p-values de Diebold-Mariano et entre dans la famille BH. Pour les cibles qui ont un run h30, le k effectif de
  la correction de Šidák augmente un peu, ce qui rend leur p minimale un peu plus prudente.

## Reste ouvert

- **Une configuration reprise d'un run garde la durée relevée.** Le formulaire prérempli depuis un run et le conseiller de
  relance (`retrain_advisor`, `max(durée du run, 18)`) partent de `config_json`, qui enregistre la durée réellement utilisée. Un
  nouveau lot sans h20 ni h30 repris d'un lot à 24 mois garde donc 24 mois. Le titre n'en dépend pas ; le lot a seulement moins
  de walk-forward.

- **Les ombres mûrissent rarement, même aux horizons courts.** Une cellule est rejugée tous les 3,5 à 6 jours en médiane, et une
  seule ombre est gardée par cellule. Les ombres actuelles datent toutes du 14 au 18/12. À mesurer : combien d'ombres
  atteignent leurs 30 appels indépendants avant d'être remplacées.
- **La garde réelle (`live_record.failing`) met 2 à 3 ans à écarter un mauvais champion h30.** Elle reste la seule sortie d'un
  titre gelé à h252, et d'un titre h20 ou h30 dont le lot n'a pas l'historique pour 18 ou 24 mois.
