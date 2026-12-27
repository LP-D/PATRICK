# Lot 4 des 200 idées quant : 25 modèles au même banc (ML1 à ML25)

Mesuré les 26 et 27/12/2026. Banc : `patrick/patrick/models/ml_bench.py`. Le code des 25 modèles, leurs tests et leurs réglages sont au commit
`dafea8c3` ; la règle de verdict est au commit `15ad1238`, écrit avant toute mesure.

## Résultat

**Aucun des 25 modèles n'est gardé : 16 sans avantage, 9 écartés.**

1. **Aucun gain corrigé d'AUC.** Le plus grand écart à la base directe est de +0,005, et aucun ne passe la correction de Holm (50 tests).
2. **Les gains de Brier ne sont que du resserrement.** Douze modèles battent nettement leur base au Brier, parce que la base est trop sûre d'elle.
   Aucun modèle du banc ne bat la simple fréquence des hausses de l'entraînement, qui n'utilise aucune variable : 0,2456, contre 0,2457 pour
   le meilleur modèle (horseshoe).
3. **L'AUC mesurée dans un bloc de test n'est pas de 0,5 en l'absence de signal.** Sur des placebos où rien n'est prévisible, une logistique fait
   en moyenne 0,506 à 5 séances et 0,512 à 20 séances. Sur les vraies données elle fait 0,516 et 0,520 : cet écart n'est pas distinguable du hasard.
   Ce point dépasse le lot : l'AUC de direction choisit les champions de PATRICK.

## Le banc

- 10 cibles choisies avant tout résultat : ^GSPC, ^FCHI, AAPL, MC.PA, EURUSD=X, USDJPY=X, GC=F, CL=F, TLT, BTC-USD. Horizons 5 et 20 séances.
- Cours arrêtés au 30/09/2025 : le holdout des runs n'est jamais lu.
- Cinq blocs de test de 21 mois (janvier 2017 à septembre 2025), mêmes dates pour toutes les cibles, entraînement sur tout le passé, purge de l'horizon.
- 24 variables tirées du cours, du VIX et du taux à 10 ans de la veille. **Ce n'est pas le vivier complet du pipeline** : le banc compare des
  méthodes, il ne prédit pas le score d'un run.
- Un seul réglage par code, fixé d'avance, sans Optuna. Un modèle mal réglé d'office peut donc être sous-estimé.
- Intervalles à 95 % par bootstrap de trimestres entiers (35 blocs), communs à toutes les cibles. p corrigées par Holm sur les 50 tests.
- Durée : secondes de processeur par entraînement, sur un fil. Reprise cible par cible après un arrêt.

### Références

| Modèle | AUC | Brier | IC | Sharpe | s |
|---|---|---|---|---|---|
| Fréquence des hausses (aucune variable) | 0,5000 | 0,2456 | | 0,92 | 0,00 |
| Logistique 4 classes | 0,5161 | 0,2579 | 0,036 | 0,27 | 0,26 |
| LightGBM | 0,5126 | 0,2944 | 0,012 | -0,04 | 1,25 |
| Logistique de la grille (rééquilibrée) | 0,5206 | 0,2635 | 0,008 | -0,08 | 0,25 |
| LightGBM de la grille (rééquilibré) | 0,5148 | 0,2963 | -0,002 | -0,07 | 1,27 |
| Forêt | 0,5150 | 0,2506 | 0,045 | 0,58 | 1,69 |
| Logistique 2 classes | 0,5178 | 0,2575 | 0,036 | 0,25 | 0,01 |
| Logistique réajustée tous les 63 jours | 0,5076 | 0,2569 | 0,032 | 0,20 | 0,11 |
| Petit réseau (3 graines) | 0,5250 | 0,2555 | 0,054 | 0,31 | 0,87 |

IC : corrélation de rang entre actifs, chaque jour. Sharpe : positions 2P − 1, un jour, frais de 5 points de base ; celui de la fréquence est
celui d'une position presque toujours acheteuse. Aucun modèle du banc ne le dépasse.

## Verdicts

Écarts orientés : positif = mieux que la base directe (le même modèle sans l'idée). La mesure principale est l'AUC, sauf ML5 (CRPS), ML16 (IC) et ML17 (Sharpe).

| Code | Idée | Base directe | AUC | Brier | Écart principal [95 %] | p Holm | Écart de Brier | p Holm | s | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| ML1 | ExtraTrees | forêt | 0,5119 | 0,2472 | AUC −0,0031 [−0,0109 ; +0,0048] | 1,000 | +0,0035 | < 0,001 | 0,46 | sans avantage |
| ML2 | Forêt honnête | forêt | 0,5083 | 0,2464 | AUC −0,0067 [−0,0136 ; +0,0002] | 1,000 | +0,0042 | < 0,001 | 1,86 | sans avantage |
| ML3 | DART | LightGBM | 0,5158 | 0,2625 | AUC +0,0032 [−0,0028 ; +0,0091] | 1,000 | +0,0319 | < 0,001 | 2,66 | sans avantage |
| ML4 | Feuilles linéaires | LightGBM | 0,5165 | 0,2993 | AUC +0,0039 [−0,0001 ; +0,0079] | 1,000 | −0,0049 | < 0,001 | 1,71 | écarté |
| ML5 | Boosting probabiliste (type NGBoost) | LightGBM valeur | 0,5165 | 0,2656 | CRPS +0,0594 [+0,0494 ; +0,0693] | < 0,001 | +0,0042 | 0,270 | 5,57 | sans avantage |
| ML6 | SVM à noyau approché (Nyström) | logistique 2 classes | 0,5012 | 0,2501 | AUC −0,0166 [−0,0398 ; +0,0066] | 1,000 | +0,0074 | 0,058 | 0,20 | écarté ² |
| ML7 | Caractéristiques aléatoires + ridge | même modèle, 100 var. | 0,5021 | 0,2529 | AUC +0,0017 [−0,0075 ; +0,0108] | 1,000 | −0,0006 | 1,000 | 0,87 | écarté ² |
| ML8 | Plus proches trajectoires | logistique 2 classes | 0,5059 | 0,2502 | AUC −0,0118 [−0,0349 ; +0,0113] | 1,000 | +0,0073 | 0,023 | 0,29 | sans avantage |
| ML9 | Logistique à coefficients variables | logistique réajustée | 0,4807 | 0,2565 | AUC −0,0269 [−0,0451 ; −0,0088] | 0,129 | +0,0004 | 1,000 | 0,31 | sans avantage |
| ML10 | Moyenne dynamique de modèles | logistique réajustée | 0,4282 | 0,2465 | AUC −0,0794 [−0,1004 ; −0,0584] | < 0,001 | +0,0104 | < 0,001 | 5,54 | sans avantage ¹ |
| ML11 | Logistique horseshoe | logistique 2 classes | 0,5088 | 0,2457 | AUC −0,0090 [−0,0218 ; +0,0039] | 1,000 | +0,0118 | < 0,001 | 0,73 | sans avantage |
| ML12 | Perte focale | LightGBM | 0,5170 | 0,2874 | AUC +0,0044 [+0,0016 ; +0,0073] | 0,095 | +0,0070 | < 0,001 | 1,51 | sans avantage |
| ML13 | Lissage près des seuils | LightGBM | 0,5146 | 0,2895 | AUC +0,0020 [−0,0028 ; +0,0068] | 1,000 | +0,0049 | < 0,001 | 1,64 | sans avantage |
| ML14 | Poids selon l'ampleur | LightGBM, poids d'unicité | 0,5170 | 0,2994 | AUC +0,0036 [−0,0010 ; +0,0082] | 1,000 | −0,0040 | 0,009 | 1,13 | écarté |
| ML15 | Mouvements ambigus écartés | LightGBM | 0,5172 | 0,3062 | AUC +0,0046 [−0,0030 ; +0,0122] | 1,000 | −0,0118 | < 0,001 | 0,96 | écarté |
| ML16 | LambdaRank | LightGBM du panel | 0,5086 | 0,2591 | IC −0,0106 [−0,0462 ; +0,0251] | 1,000 | −0,0080 | 0,073 | 0,33 | sans avantage |
| ML17 | Perte de Sharpe | logistique 2 classes | 0,5233 | 0,2940 | Sharpe +0,3272 [+0,0210 ; +0,6334] | 0,924 | −0,0365 | < 0,001 | 0,04 | écarté |
| ML18 | Multi-tâche entre horizons | même réseau, 1 horizon | 0,5213 | 0,2550 | AUC −0,0036 [−0,0095 ; +0,0023] | 1,000 | +0,0005 | 1,000 | 0,62 | sans avantage |
| ML19 | Transfert classe → actif | LightGBM | 0,5162 | 0,2773 | AUC +0,0036 [−0,0054 ; +0,0126] | 1,000 | +0,0171 | < 0,001 | 1,78 | sans avantage |
| ML20 | Group DRO | logistique 2 classes | 0,5164 | 0,2571 | AUC −0,0013 [−0,0050 ; +0,0023] | 1,000 | +0,0004 | 1,000 | 0,23 | écarté ² |
| ML21 | Invariance entre époques | logistique 2 classes | 0,5104 | 0,2496 | AUC −0,0074 [−0,0206 ; +0,0059] | 1,000 | +0,0079 | < 0,001 | 0,00 | sans avantage |
| ML22 | Apprentissage confiant | LightGBM | 0,5173 | 0,3886 | AUC +0,0047 [−0,0067 ; +0,0162] | 1,000 | −0,0942 | < 0,001 | 3,94 | écarté |
| ML23 | Mixup temporel | LightGBM | 0,5146 | 0,2897 | AUC +0,0020 [−0,0029 ; +0,0069] | 1,000 | +0,0047 | < 0,001 | 1,07 | sans avantage |
| ML24 | Arbre distillé | LightGBM | 0,5142 | 0,2566 | AUC +0,0016 [−0,0145 ; +0,0177] | 1,000 | +0,0378 | < 0,001 | 0,86 | sans avantage |
| ML25 | Longueur d'historique choisie | logistique réajustée | 0,5080 | 0,2619 | AUC +0,0003 [−0,0077 ; +0,0084] | 1,000 | −0,0050 | 0,014 | 0,22 | écarté |

¹ La règle disait « écarté » pour une perte d'AUC de 0,079. Cette perte est un biais de mesure (section suivante) : verdict corrigé après coup.
² Écarté par le seul critère de coût (plus de 10 fois la base, sans gain corrigé), pas pour une perte démontrée. Le coût reste sous une seconde.

Aucun de ces codes n'existait dans PATRICK. Les plus proches étaient QT36 (coefficients rapprochés de la classe, voisin de ML19) et les poids de récence
(`fit_options`, voisins de ML25).

### Ce que chaque question a donné

- **ML5** : CRPS bien meilleur que LightGBM à écart-type constant (0,622 contre 0,681), mais moins bon qu'une loi normale constante (0,599). Il ne
  fait que moins surapprendre.
- **ML7, « la complexité aide-t-elle ? »** : non. De 100 à 4 000 variables aléatoires pour 1 000 lignes, l'AUC passe de 0,500 à 0,502, et reste 0,016 sous la
  logistique simple [−0,031 ; −0,001].
- **ML14** : le poids selon l'ampleur dégrade le Brier face aux poids d'unicité, sans gain d'AUC démontré.
- **ML17** : Sharpe de 0,57 contre 0,25 pour la logistique (p brute 0,037, p de Holm 0,92), sous le 0,92 de la position constante.
- **ML20** : la perte du pire régime passe de 0,7745 à 0,7715, un gain sans portée pratique.
- **ML22** : écarter les étiquettes « douteuses » retire ce que le modèle ne sait pas prévoir. Il devient très sûr de lui (Brier 0,389).
- **ML24** : l'arbre court est aussi bon que LightGBM à l'AUC et mieux calibré, mais il ne reproduit que 7 à 17 % de la variance de ses prévisions (6 cas
  contrôlés). Il ne peut donc pas servir à expliquer le champion.

## Le biais de l'AUC dans un bloc fini

Placebo : le signe de tous les rendements d'une date est tiré à pile ou face, le même pour tous les actifs. Volatilité et corrélations restent, la
direction devient imprévisible. Moyenne sur 20 graines, logistique à 2 classes :

| Blocs de test | Horizon | AUC placebo (écart-type entre graines) | AUC réelle |
|---|---|---|---|
| 21 mois | 5 | 0,506 (0,009) | 0,516 |
| 21 mois | 20 | 0,512 (0,017) | 0,520 |
| 15 mois | 5 | 0,508 (0,009) | 0,515 |
| 15 mois | 20 | 0,517 (0,018) | 0,509 |

Explication probable, non démontrée : dans une période finie, un cours haut par rapport à la moyenne de la période a moins de hausses devant lui. Ce
retour à la moyenne n'existe que dans l'échantillon, mais il se retrouve à l'entraînement comme au test, et les variables d'écart au cours moyen le captent.

Le biais s'inverse pour un modèle qui réapprend le niveau moyen pendant le bloc de test. Sur placebo, ML9 fait 0,492 (8 graines) et ML10 0,452 (une
graine). Leurs AUC réelles (0,481 et 0,428) ne montrent donc pas qu'ils se trompent de sens.

**Limites.** Biais mesuré sur ce banc (24 variables, une logistique), pas sur le pipeline, ses 150 colonnes et ses vrais holdouts. Les écarts entre deux modèles
y sont moins sensibles qu'un niveau comparé à 0,5, sauf quand un seul des deux s'adapte en cours de bloc. Le placebo, la référence « fréquence » et les
mesures par régime ont été ajoutés APRÈS lecture du premier tableau : ils servent à l'expliquer, et n'ont fait passer aucun modèle à « gardé ».

## Décision

- **Gardé** : le banc (`models/ml_bench.py`, références dans `models/ml_entries.py`), outil de mesure. Rien dans PATRICK ne l'appelle.
- **Retiré** : le code des 25 modèles (règle commune 4), récupérable au commit `dafea8c3`.
- **À brancher** : rien. Aucune inscription dans `models/registry.py`.
- **À décider par Léon** : mesurer le même placebo dans le vrai pipeline (AUC de validation et de holdout, par horizon). S'il s'y retrouve, les seuils
  qui comparent une AUC à 0,5 seraient à recaler sur un placebo.

## Refaire les mesures

```
python -m patrick.models.ml_bench export --work DOSSIER
python -m patrick.models.ml_bench run --work DOSSIER --shard 0/2      # et 1/2 dans un second terminal
python -m patrick.models.ml_bench report --work DOSSIER
python -m patrick.models.ml_bench run --work DOSSIER --placebo 1
```

Au commit `dafea8c3`, ces commandes refont les 25 modèles (environ une heure de calcul sur deux fils) ; `--placebo` y est sans graine.
