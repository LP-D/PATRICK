# Suivi des 200 idées (`patrick-200-idees-2026-12-04.md`)

Codes : **I** = implémentation, **A** = amélioration, **C** = correction, **D** = affichage (numéro de la liste).
Règles suivies : une PR par paquet ; une règle qui change la définition d'un run ne vaut que pour les runs neufs (les runs
enregistrés se rejouent à l'identique, champ hors hachage quand il garde l'ancienne valeur) ; golden régénéré par
`golden-regen.yml` quand un paquet le fait bouger ; une idée [S] n'est livrée qu'en option, avec sa mesure.

## Déjà faits avant ce suivi

| Codes | Où |
|---|---|
| C1, C2, C3, C4, C5, C13, C15, C16, C17, C19, C20, C21, C23 | PR 127 (lot 1) |
| C6, C7, C8 | PR 127 (lot 2) |
| C11, C31, C32, C40 | PR 127 (lot 3) |
| I5 (informatif), I7, A8 | PR 128 (lot 4) |
| Exclus d'origine (autre fil) : prix figés des cibles, mutants dsr/DM, simulateur dans `holdout_access`, DM sur score continu | ADR 0035, PR 124, PR 126, ADR 0036 |

## Paquets

| Paquet | Thème | Codes | État |
|---|---|---|---|
| 1 | Comptage des essais, DSR, famille BH | C14, C22, C26, C35, C43, C44, C50 | fait (PR du paquet 1) |
| 2 | Fuites et purge (runs neufs) | C9, C10, C12, A6, A12 | fait (PR du paquet 2) |
| 3 | Simulateur, fonds, Black-Litterman | C25, C28, C29, C45, C46, I9, I10, I14, I15, I47 | fait (PR du paquet 3) |
| 4 | Honnêteté de l'interface | C27→D41, C30, C33, C34, C47, C49, D20, D38, D47 | fait (PR du paquet 4) |
| 5 | Dette et outillage | C18, C24, C36, C37, C38, C39, C41, C42, C48 | fait (PR du paquet 5) ; C37-C39 à Léon |
| 6 | Duel et sélection | I1, A35, I40, A7, A9, A10, A11, A24 | fait (PR du paquet 6) ; A9 à Léon ; I35 déplacé au paquet 8 |
| 7 | Calibration et probabilités | I3, I4, I16, I17, I18, A26, A27, A38 | fait (PR du paquet 7) ; méthode de calibration par défaut à Léon |
| 8 | Dérive et live | I22, I23, I24, I35, I48, A28, A29, D12, D13, D17, D28, D29, D30 | fait (PR du paquet 8) ; promotion automatique d'une ombre à Léon |
| 9 | Validation statistique avancée | I6, I13, I37, I38, I39, A16, A46, A47, A50 | fait (PR du paquet 9) |
| 10 | Affichage d'un run | D1, D2, D3, D4, D5, D6, D7, D8, D9, D10, D11, D19, D48 | fait (PR du paquet 10) ; D10 reporté |
| 11 | Affichage simulateur et fonds | D14, D15, D16, D31, D32, D36, D39, D49 | fait (PR du paquet 11) |
| 12 | Affichage global et navigation | D18, D21, D22, D23, D24, D25, D26, D27, D33, D34, D35, D37, D40, D42, D43, D44, D45, D46, D50 | fait (PR du paquet 12) ; D25 déjà fait, D42 passe au paquet 17 avec I44, D37 sans ouverture au réseau local (décision) |
| 13 | Performance | A1, A2, A3, A4, A5, A18, A19, A20, A30, A36, A37, A48, A49 | fait (PR du paquet 13) ; A36 déjà fait, A19 mesuré et écarté, A2/A5 à chronométrer machine au repos, A20 après le paquet 17 |
| 14 | Données et robustesse | A17, A31, A32, A33, A39, A41, A42, A43, A45 | fait (PR du paquet 14) ; A33 déjà fait ; chiffrement du patrimoine partagé sur option (phrase à poser sur les deux PC) |
| 15 | Nouvelles cibles et modèles | I2, I8, I11, I12, I21, I26, I27, I28, I42 | fait (PR du paquet 15) ; tout sur option ; I26 et I28 mesurés, non branchés |
| 16 | Variables et sélection | I19, I20, I29, I30, I31, I45, I46, A13, A14, A21, A22, A23, A25 | fait (PR du paquet 16) ; nouvelles variables et méthodes sur option ; A13 non faisable, documenté |
| 17 | Outils et reproductibilité | I25, I32, I33, I34, I36, I41, I43, I44, I49, I50, A15, A40, A44, A34 | fait (PR du paquet 17) ; I25, I34, I36, A34, A40 mesurés ; I25 et I41 non branchés dans le fonds (décision) ; D42 livré avec I44 |

Décisions laissées en suspens : tranchées le 2026-12-11, Léon les ayant déléguées (ADR 0038, branche `feat/decisions-200-idees`).
Faits : DeLong décisif (C27), promotion automatique d'une ombre (I35), température préremplie (A38), I29/I30/I31 dans le formulaire,
`patrick simulate --meta-sizing` (I41). Refusés, avec leur raison : 6 plis (A9), retrait du code conservé (C37-C39), réseau local (D37),
SHAP par pli (D10). A4 validé tel quel ; I25 et I26 non branchés ; A41 : phrase à poser par Léon sur les deux PC.

## Paquet 1 : détail

| Code | Verdict | Ce qui change |
|---|---|---|
| C14 | faux positif | `n_configs` sert bien : il est rendu (`n_simulation_configs_on_target`), affiché à part du compteur du DSR |
| C22 | fait | la lecture BH (run, cible) dit « famille m = n : k avec un test, u sans test entrées avec p = 1 » quand u > 0 |
| C26 | vérifié, test ajouté | `fund/kpis.py::deflated` filtre déjà les week-ends ; un test le fige |
| C35 | fait | simulateur : indice de volatilité ou de taux sans Sharpe déflaté, avertissement « P&L illustratif » ; pilote des fonds : motif d'exclusion `untradable` (la vraie base suit 13 indices de ce genre : ^VIX, ^TNX, ^MOVE... leurs règles seront retirées au prochain cycle, historique gardé) |
| C43 | fait | la lecture du PBO (run, cible) cite les essais incomplets et les runs d'un autre découpage exclus |
| C44 | fait (runs neufs calibrés) | sous 10 lignes de calibration pour une classe, l'isotonique cède la place à Platt (walk-forward et calibrateur exporté) ; `models.calibration_min_class_rows`, hors JSON et hors hachage à 0 |
| C50 | fait | le DSR du simulateur compte les essais de la cible **à l'horizon du run** (+ la simulation), comme le compteur d'essais du run ; METHODOLOGY.md section 4 le dit, et le paragraphe périmé « DSR pas appelé » est corrigé |

## Paquet 2 : détail

| Code | Verdict | Ce qui change |
|---|---|---|
| C9 | fait | cible : `bfill` retiré (sans effet sur une cible ingérée, coupée à sa première cotation) ; Kalman des runs neufs : départ à la première valeur finie |
| C10 | fait (runs neufs) | `kalman_mm` : covariances par les moments des différences, indépendantes de la longueur du train (l'ancienne règle : r = 15,8 à 1 500 lignes, 1 370 à 6 000 pour un vrai bruit de 0,25) |
| A6 | option, avec sa mesure | `kalman_em` (EM) dans le formulaire : 4,5 s par série à 1 500 lignes, 18 s à 6 000 ; les moments sont la règle des runs neufs |
| C12 | faux positif (walk-forward) | le train précède le test, aucune fenêtre ne fuit ; la fuite par les fenêtres n'existe qu'en CPCV (A12). Docstring de l'embargo et METHODOLOGY corrigées |
| A12 | fait (runs neufs, CPCV) | purge après chaque groupe de test = plus longue fenêtre des familles du run (`features/lookback.py`) : 252 par défaut, 756 avec cycles longs ou Guida |

Les runs enregistrés gardent `kalman` et leur purge (valeurs écrites dans leur configuration). Le golden master change (le pipeline des
runs neufs utilise `kalman_mm`) : régénéré par `golden-regen.yml`.

## Paquet 3 : détail

| Code | Verdict | Ce qui change |
|---|---|---|
| C25 | fait | `short_carry_bps_per_year` : portage des courts distinct (None = même taux, comportement d'avant) |
| C28 | fait | mode seuil sans P(hausse) : sens de la prédiction (le seuil ne trie rien), compté dans le résultat ; mode `direction` ajouté ; les fonds exigeaient déjà une P(hausse) en mode score |
| C29 | fait | `leverage_scale` (mode et paramètre) ; `heuristic_leverage`/`kelly_fraction` acceptés comme anciens noms |
| C45 | fait | vues Black-Litterman : p · hausse − (1 − p) · baisse, tailles mesurées sur 5 ans (repli gaussien sans historique) ; `view_method` par vue |
| C46 | fait | prior HRP dit dans l'interface (colonne, avertissement), le module et KNOWN_ISSUES |
| I9 | fait | mode `vol_target` |
| I10 | fait | mode `kelly` (μ/σ² à partir de P(hausse) et des tailles mesurées avant le segment) |
| I14 | fait | intervalle du Sharpe Newey-West (Lo 2002) au résultat |
| I15 | fait | PSR au résultat ; `strategylab.robustness.psr` passe par la même fonction |
| I47 | fait | seuils de P(hausse) par les coûts (analytiques, sans recherche sur les signaux) au résultat et mode `cost_threshold` |

## Paquet 4 : détail

| Code | Verdict | Ce qui change |
|---|---|---|
| C27 → D41 | fait ; DeLong décisif depuis l'ADR 0038 (unilatéral 5 %, victoire dans le bruit → ombre) | frise des champions : critère, écart, DeLong p et blocs indépendants de chaque remplacement, badge « dans le bruit » (p ≥ 0,05) et bilan par horizon. Aucun des 400 derniers duels en base n'a de DeLong (enregistré depuis la PR 126, l'appli installée est à la PR 121) : « écart non testé » s'affiche |
| C30 | fait | dérive : « données stables · concept non testable » (badge neutre) tant que les 30 appels indépendants manquent, avec les années de live encore nécessaires |
| C33 | fait | avis d'ensemble de /reel : « k/n non calibrée(s) ». Mesuré : 866 champions configurés avec calibration n'ont aucune P(hausse) live calibrée (exports sans calibrateur : valeur exacte, réseau, classes absentes, export d'avant le 18/10) |
| C34 | fait | balises de méthode sur la page d'un run (`tracking/method_tags.py`) : règles plus anciennes qu'un run neuf (1-SE, critère F1, méthode v1, classes par bornes, jours figés, Kalman d'origine) |
| C47 | confirmé, corrigé | 263 des 519 news étaient périmées (vues > 72 h après parution) et servaient de référence à la nouveauté des vraies news ; elles n'en servent plus (`novelty.VERSION` 2). Aucune variable d'entraînement n'en dépendait encore (porte de l'historique fermée) |
| C49 | fait | 31 des 33 termes orphelins rattachés (`glossary_terms`), 2 retirés (rejeu sur patrimoine, sans page) ; 12 termes d'exploration rattachés aussi ; test de garde |
| D20 | fait | taux de base (hausses réelles, test et holdout) sous les chiffres de tête d'un run et dans la comparaison |
| D38 | fait | appels de note DSR, PBO, BH-FDR, p-values, persistance, Acc_dir… sous les chiffres de tête d'un run |
| D47 | fait | comparaison de runs : ligne « Méthode » et bandeau qui nomme les règles qui diffèrent |

## Paquet 5 : détail

| Code | Verdict | Ce qui change |
|---|---|---|
| C18 | fait (runs neufs) | `output.dir_in_hash` : faux pour un run neuf, `config_hash` ne dépend plus du dossier de sortie ; un run enregistré garde son hachage et ses études Optuna. La base Optuna reste dans le dossier du run |
| C24 | confirmé, mesuré, signalé | TTE.PA : passé rééchelonné de −1,2 à −2,0 % entre les photos du 20/09 et du 07/12 (AAPL −0,08 %, MSFT −0,2 %). Les photos restent immuables (un run rejoue la sienne) ; le live d'un champion lit la dernière photo, donc ses variables de NIVEAU (Kalman de chaque colonne de prix, régimes par niveau de la méthode 1) s'écartent de l'entraînement. Chaque nouvelle photo note désormais `readjusted_vs_previous` (min, max, n). Rendre ces variables invariantes d'échelle est une décision de modélisation (paquet 16) |
| C36 | clos | les causes de la CI rouge du 8 au 16/10 sont toutes retrouvées dans les journaux (KNOWN_ISSUES) |
| C37 | refusé (ADR 0038) | `trial.category` : retrait par reconstruction de la table `trial` (la plus grosse après `prediction`) ; sans gain fonctionnel, je ne l'ai pas fait sans accord |
| C38 | refusé (ADR 0038) | `exclude_symbol`, `list_drift_psi_history`, `list_phase9_snapshots` restent dans « plomberie future volontaire » (KNOWN_ISSUES) |
| C39 | refusé (ADR 0038) | `research/phase9.py` gardé par la décision du 2026-08-11 |
| C41 | fait | docstring de `build_target` : base des régimes selon la méthode (niveau / volatilité), bande plate, `sign_first` |
| C42 | fait | `tests/repo/test_literal_start_dates.py` : cliquet sur les dates de début littérales des tests qui passent par l'ingestion (29 fichiers figés, aucun nouveau) |
| C48 | fait | `.github/workflows/extras-windows.yml` : installe `deep` et `rl` sous Windows (hebdomadaire, à chaque changement de `pyproject.toml`), importe torch / gymnasium / SB3 et lance leurs tests ; lien gardé par `test_dependency_floors.py` |

## Paquet 6 : détail

| Code | Verdict | Ce qui change |
|---|---|---|
| I1 | fait | `LogisticRegression` (filet élastique, saga, classes pondérées ; `models/linear.py`) : 6e algorithme proposé, hors des listes par défaut (comme les réseaux) pour garder la configuration et le hachage des runs ; Optuna règle `C` et `l1_ratio` ; valeur exacte : `ElasticNet` ; explication par permutation. Passe toute la chaîne (test lent de bout en bout) |
| A35 | fait (informatif) | à chaque duel, la configuration du challenger est rejouée avec la logistique sur le même holdout (lecture « diagnostic ») ; `duel_outcome.linear_score` / `beats_linear` (migration 0065), duel archivé, journal du worker, frise des champions (« ne bat pas la référence logistique »). La règle de décision ne change pas |
| I40 | fait (informatif) | `validation/effective_trials.py` : nombre effectif d'essais d'après la corrélation des prédictions de test des essais du scan (base + archive Parquet). Li et Ji retenu pour le DSR ; ONC (variante hiérarchique) donné pour information : sur 20 runs archivés de 10 essais, ONC sautait de 10 à 1 grappe quand Li et Ji donnait 4 à 7. Simulateur : `deflated_sharpe_effective` à côté du DSR habituel ; page d'un run : « ≈ e paris distincts ». Un run à présélection n'a de prédictions que pour ses finalistes : pas de mesure, le compteur brut reste |
| A7 | fait | Sidak à k effectif (Li et Ji sur les P(hausse) holdout des meilleurs essais des runs de la cible), mesuré seulement pour les cibles que BH pourrait retenir ; `sidak="raw"` redonne l'ancien. Base réelle : k effectif < k pour 9 des 38 cibles mesurées, 23 cibles retenues dans les deux cas ; 0,6 s puis 0,1 s (mémorisé) |
| A9 | refusé (ADR 0038) | 6 plis au lieu de 5 : le PBO walk-forward passerait de 4 à 6 blocs (seuil de fiabilité 6), pour ~20 % de calcul en plus par run. Gardé à 5 : le PBO fiable est celui du CPCV |
| A10 | fait | PBO sur le critère de sélection du dernier run (`selection_metric` : AUC_dir pour un run neuf, IC pour la valeur exacte, F1_dir avant le critère) ; le résultat dit la mesure employée |
| A11 | fait (runs neufs) | `validation.metric_digits` : 4 décimales pour un run enregistré (hors hachage), aucun arrondi pour un run neuf (scan, Optuna, holdout, CPCV, références) ; balise de méthode « mesures arrondies ». Golden régénéré |
| A24 | mesuré, documenté | `validation/duel_noise.py` : à talent égal, le challenger gagne 48 à 51 % des duels (125 à 500 lignes indépendantes) ; `BRIER_TOLERANCE` n'en annule que 0,1 à 0,4 % (6 à 9 % à tolérance nulle) ; DeLong décisif à 5 % unilatéral : 4 à 5 %. Éclaire la décision C27 |
| I35 | déplacé | le challenger en ombre touche la prédiction quotidienne et l'élagage : traité avec le live (paquet 8) |

## Paquet 7 : détail

Mesures I16, I17, A38 : données synthétiques à 4 classes déséquilibrées (12 / 38 / 38 / 12 %), 600 lignes de test, 6 graines, calibration
sur les ~7,5 % de l'entraînement (135 lignes pour 1 800 d'entraînement, 67 pour 900). « sans » = pas de calibration (le modèle voit alors
tout l'entraînement).

| Entraînement | Méthode | Brier P(hausse) LR / RF / XGB | ECE adaptative LR / RF / XGB | RPS LR / RF / XGB |
|---|---|---|---|---|
| 1 800 | sans | 0,1951 / 0,2002 / 0,1988 | 0,046 / 0,060 / 0,036 | 0,138 / 0,136 / 0,126 |
| 1 800 | isotone | 0,2019 / 0,2030 / 0,2046 | 0,070 / 0,065 / 0,054 | 0,128 / 0,130 / 0,131 |
| 1 800 | Platt | 0,2005 / 0,2035 / 0,2093 | 0,074 / 0,071 / 0,095 | 0,127 / 0,129 / 0,132 |
| 1 800 | température | 0,1943 / 0,2001 / 0,2002 | 0,036 / 0,047 / 0,052 | 0,136 / 0,138 / 0,128 |
| 1 800 | Venn-Abers | 0,1987 / 0,2019 / 0,2035 | 0,062 / 0,060 / 0,065 | 0,127 / 0,129 / 0,130 |
| 900 | sans | 0,2053 / 0,2054 / 0,2126 | 0,070 / 0,059 / 0,066 | 0,145 / 0,140 / 0,136 |
| 900 | isotone | 0,2251 / 0,2209 / 0,2264 | 0,124 / 0,108 / 0,108 | 0,141 / 0,141 / 0,143 |
| 900 | Platt | 0,2180 / 0,2218 / 0,2313 | 0,114 / 0,121 / 0,121 | 0,138 / 0,140 / 0,145 |
| 900 | température | 0,2036 / 0,2081 / 0,2114 | 0,059 / 0,077 / 0,047 | 0,142 / 0,143 / 0,135 |
| 900 | Venn-Abers | 0,2116 / 0,2133 / 0,2196 | 0,089 / 0,095 / 0,097 | 0,134 / 0,136 / 0,139 |

| Code | Verdict | Ce qui change |
|---|---|---|
| I3 | fait | `prediction.p_cls0..3` (migration 0066) : les 4 probabilités du holdout, des plis de test de l'essai réglé et des prédictions réelles (celles du calibrateur quand le bundle en a un) ; pas pour les prédictions de scan (volume). L'archive Parquet les garde, une archive antérieure se restaure avec NULL |
| I4 | fait | `RPS_4cls` (classes ordonnées : se tromper d'une classe coûte moins que de deux) et `LogLoss_4cls` dans les mesures de chaque pli, du holdout et du scan |
| I16 | fait (option) | `calibration_method="venn_abers"` : Venn-Abers inductif un contre tous, renormalisé ; calcul exact par place du score parmi ceux de la calibration (12 s → 0,01 s par ajustement). Meilleur RPS pour la logistique, pas pour P(hausse) |
| I17 | fait (option) | `calibration_method="temperature"` : une température pour les 4 classes, la classe prédite de chaque ligne ne change pas. Seule calibration mesurée qui ne dégrade pas le Brier de P(hausse) (meilleure que « sans » pour la logistique) ; ne corrige pas des proportions de classes faussées (RPS). En réel, les 4 probabilités gardées sont désormais celles du calibrateur |
| I18 | fait | `validation/conformal.py::class_sets` : ensembles conformes Mondrian sur les 4 classes, un seuil par classe ; couverture 80 % classe par classe, classes rares comprises (test par simulation). Se lit sur `p_cls0..3` |
| A26 | fait (informatif) | test de Spiegelhalter dans `calibration_drift` (`spiegelhalter_z`, `spiegelhalter_p`, `miscalibrated`), variance multipliée par l'horizon ; « dégradée » garde sa définition |
| A27 | fait | ECE à bacs d'effectif égal (`ECE_up_q`) à côté de l'ECE habituelle |
| A38 | mesuré | SMOTE ne change presque rien à la calibration (Brier +0,000 à +0,003 avec calibration) : pas de raison de le couper. C'est la calibration isotone elle-même qui dégrade le Brier sur peu de lignes (+0,005 à +0,007 à 135 lignes, +0,015 à +0,020 à 67) et fait exploser la log-loss (probabilités nulles). Méthode préremplie au lancement et dans la relance « calibrer » : température (ADR 0038) |

## Paquet 8 : détail

Mesures (vraie base en lecture seule et simulations, `scratchpad` de la session) :

- A29 : sur la vraie base, 98,4 % des 25 320 PSI mesurés dépassaient 0,25 et les 3 129 cellules mesurées étaient au niveau « dérive ».
  Simulation (référence sur l'entraînement, fenêtre de 30 lignes, variables persistantes AR(1) de 0,9 à 0,995, aucune vraie dérive) :
  73 à 100 % de fausses alertes au seuil commun 0,25, 6 à 8 % avec le seuil propre (quantile 95 % des PSI des fenêtres passées) et
  les bacs lissés.
- A28 : Page-Hinkley (tolérance 0,05, seuil 12) sur des appels indépendants sans dérive : 0 à 1,9 % de fausses alertes de 30 à 250
  appels, réussite de 50 à 65 %. Une baisse de 15 points à mi-parcours (250 appels) est détectée 42 % (55 → 40 %) et 39 % (65 → 50 %)
  des fois, délai médian 76 à 79 appels : le test ne voit que les ruptures franches, ce que son seuil assume.
- I23 : ADWIN (baisse seulement) à fausses alertes égales détecte moins que Page-Hinkley : 2 à 17 % pour δ de 0,002 à 0,2 (fausses
  alertes ≤ 3,5 %), 28 % à δ = 0,5 (≈ 4 %) contre 42 % : gardé informatif, à côté de Page-Hinkley.

| Code | Verdict | Ce qui change |
|---|---|---|
| A29 | fait | PSI à bacs lissés (pseudo-effectif 0,5 par bac) et seuil propre à chaque variable, quantile 95 % des PSI de ses fenêtres passées sans recouvrement, jamais sous 0,25 (`drift.psi_null_threshold`, `drift_psi_history.threshold`, migration 0067). La politique compte une variable « significative » au-delà de son seuil propre quand il existe ; les mesures antérieures gardent 0,25 |
| A28 | mesuré | Page-Hinkley gardé tel quel (tolérance 0,05, seuil 12), fausses alertes et puissance chiffrées ci-dessus ; sa statistique est maintenant tracée par `page_hinkley_test(return_path=True)` (plus de seconde récurrence dans `/derive`) |
| I23 | fait (informatif) | `drift.adwin_test` (δ 0,5, 10 appels par côté) : coupure et réussite avant / après, dans la politique (`concept_drift_adwin`) et sur le graphique de Page-Hinkley de `/derive` ; ne décide rien |
| I22 | fait | rupture de la volatilité de la cible (Bai-Perron sur la moyenne hebdomadaire des \|rendements\| des 3 dernières années, `drift_policy.structural_break`), cherchée à chaque mesure du PSI et gardée dans `drift_break` ; une rupture postérieure à l'entraînement donne l'action « rupture de régime », entre « à ré-entraîner » et « à surveiller » |
| I24 | fait (informatif) | `live/extrapolation.py` : distance de Mahalanobis (covariance de Ledoit-Wolf) du jour au centre des lignes d'entraînement, rendue en rang parmi elles ; au-delà de 0,99, le signal est une extrapolation (`prediction.live_extrapolation`) |
| I48 | fait | `conformal.live_set` : ensemble conforme de direction du signal du jour à 80 %, calibré sur les 500 dernières P(hausse) hors échantillon du modèle (plis, holdout, réel jugé) ; `prediction.live_conformal` = up / down / both / none |
| I35 | fait | challenger battu de moins de 0,01 (ou par la seule tolérance du Brier) gardé en ombre : meilleur essai, modèle et prédictions hors échantillon conservés, statut « shadow » (jamais pris pour le modèle de sa cellule), prédit chaque jour en `split='shadow'` après les champions (jamais au journal, dans les fonds ni sur /predictions). Bilan contre le champion sur les mêmes jours (réussite, Brier, McNemar exact sur les appels indépendants) dans l'historique des champions. Une seule ombre par cellule ; une ombre promue cesse d'en être une ; un challenger qui reproduit le champion (mêmes classes et mêmes P(hausse) sur le holdout) est élagué, pas gardé. Promotion automatique d'une ombre nettement meilleure en réel (`shadow_ahead` + Brier pas pire) : faite (ADR 0038, `champions.promote_ahead_shadows`, après les signaux de la nuit) |
| D12 | fait | icône ⚠ à côté du signal quand le jour est une extrapolation, détail dans la bulle |
| D13 | fait | « Pas d'avis » à la place de la classe quand l'ensemble conforme garde les deux directions (ou aucune) ; la classe la plus probable reste dans la bulle |
| D17 | fait | « Pourquoi pas de signal du jour ? » dans la bulle : pas de modèle, modèle sans prédiction, champion suspect, pas de prédiction réelle, données arrêtées, cours figés, prédiction en retard sur les données (`tracking/no_signal.py`) |
| D28 | fait | `/derive` : réussite live glissante avec bande de Wilson à 95 % et taux de base « toujours hausse » sur la même fenêtre (`live_record.rolling_record`) |
| D29 | fait | la statistique de Page-Hinkley tracée avec son seuil existait sur `/derive` ; la bulle d'une case de /predictions y mène directement (`/derive?target=…&horizon=…`), ADWIN ajouté au graphique |
| D30 | fait | `/derive` : PSI par variable en barres triées avec les traits 0,10 et 0,25 et le seuil propre de chaque variable (losange), barre rouge au-delà |

Correction faite en passant (paquet 7) : la statistique `sqlite_stat1` de `idx_pred_split`, plafonnée par l'`ANALYZE` échantillonné
(1 001 lignes par échantillon sur 33 millions), faisait choisir cet index à une dizaine de requêtes « par essai » ; elle est ramenée à
un ordre de grandeur réaliste après chaque analyse (`db.realistic_split_stat`).

## Paquet 9 : détail

Mesures (simulations, `scratchpad` de la session) :

- I6 : Giacomini-White sous H0 (pertes 0/1 indépendantes, 2 000 tirages) : rejet à 5 % de 5,5 % (1 000 lignes), 7,2 % (300 lignes,
  h = 1), 4,9 % (h = 5), 2,2 % (h = 20). La première version (lignes chevauchantes, Newey-West, loi du χ²) rejetait 15 à 18 % à h > 1 :
  corrigée par une ligne sur `h`, un instrument lissé (moyenne des 20 derniers écarts déjà jugés), Ω non centrée et la loi F. Sur un
  avantage qui change de signe tous les 60 jours (aucun avantage moyen), le GW rejette 51 % du temps contre 27 % pour le DM.
- I13 : les valeurs ponctuelles des intervalles égalent l'AUC de scikit-learn, le Brier et le F1 du projet ; l'intervalle se resserre
  avec le nombre de lignes (100 → 1 600).
- I38 : sur des holdouts sans talent à rendements persistants, la p-value du placebo par blocs passe sous 5 % environ 6 % du temps.
- I39 : 45 essais donnent 5,0 ans pour un Sharpe de 1, la figure de Bailey et al. (2014).
- I37 / A46 : mondes GARCH-t (kurtosis en excès ~4,5, autocorrélation des carrés 0,08) et bootstrap par blocs (~4,1 ; 0,08), contre
  0,06 et -0,05 pour la marche gaussienne ; Sharpe « oracle » (signe du facteur) de 0,45 ± 0,58 sur 4 ans dans le monde faible (40
  tirages), 4,8 dans le monde fort. Un monde coûte ~36 s en local.

| Code | Verdict | Ce qui change |
|---|---|---|
| I6 | fait (informatif) | `validation/giacomini_white.py` sur les mêmes pertes que le DM de chaque baseline ; `dm_result.gw_stat`, `gw_p_value`, `gw_slope` (migration 0068) ; ligne « Giacomini-White (avantage selon l'état) » sur la page d'un run. N'entre ni dans la famille BH ni dans le duel |
| I13 | fait | `metric_panel.bootstrap_intervals` : intervalles à 95 % de l'AUC dir., du Brier de P(hausse) et du F1 dir. du holdout du meilleur essai, bootstrap stationnaire à blocs de `max(h, 5)` séances, sur la page d'un run (calculés à l'affichage, rien en base) |
| I37 | fait | `null_world_support` : mondes `garch` (GARCH(1,1) à innovations de Student 4 ddl) et `bootstrap` (blocs tirés indépendamment pour la cible et chaque variable d'une longue série GARCH-t de référence : le dépôt n'embarque aucun vrai rendement) ; `test_realistic_null_worlds_keep_the_same_guards` : borne binomiale, aucun rejet BH, DSR et PBO |
| I38 | fait | `placebo.block_permutation` : loi nulle de l'AUC et du F1 du holdout par permutation des étiquettes en blocs de `max(h, 5)` lignes, p-value unilatérale, sur la page d'un run |
| I39 | fait | `history_length.minimum_backtest_length` (Bailey, Borwein, López de Prado et Zhu 2014) avec le compteur cumulé d'essais (effectif quand il est mesuré), contre la période de test du run ; ligne « Historique minimal (MinBTL) », en avertissement quand la période est plus courte |
| A16 | fait | `mutation.yml` écrit le diff de chaque survivant (journal et artefact `survivors-diff.txt`, `mutation_summary.py --names`) ; `tests/validation/test_mutation_survivors.py` (ajouté à la sélection de mutmut) vise les survivants : mutants attrapés de 87 à 96 % (fdr 112 → 130/131, pbo 109 → 146/147, purge 43 → 60/64, cpcv 230 → 257/265, embargo 12 → 13/14, exécution GitHub du 2026-12-08) ; les 15 survivants restants de ces modules sont équivalents (détail dans KNOWN_ISSUES) ; dsr et diebold_mariano restent à l'autre fil |
| A46 | mesuré | monde `weak` (même facteur lent, poids 0,0003) ; `test_power_on_weak_signal_worlds_is_measured` écrit la part des mondes vus (DSR ≥ 0,95, DM « meilleur » < 5 %) dans le résumé de l'exécution, sans seuil |
| A47 | fait | `validity.yml` : 50 mondes nuls, 6 à signal, 8 GARCH, 8 bootstrap, 8 faibles, en 8 tranches parallèles (`PATRICK_WORLD_SHARD`) puis un job de verdict qui relit les JSON (`PATRICK_WORLD_NO_COMPUTE`) ; la famille BH est relue des JSON (une base par tranche) |
| A50 | fait | `tests/features/test_target_properties.py` (Hypothesis) : seuils et étiquettes d'entraînement indépendants des prix postérieurs à la coupe, aucune étiquette sur les `h` derniers points, classes dans 0..3, signe et ordre des classes respectés |

## Paquet 10 : détail

Mesures sur la vraie base (lecture seule, 2026-12-08) :
- D2 : 4 060 champions ont une AUC de holdout et des prédictions du holdout ; 1 485 ont un holdout lu par plusieurs runs (registre
  `holdout_access`, tenu depuis l'ADR 0005) et 138 d'entre eux cessent de battre le hasard de façon sûre une fois le gain attendu du
  meilleur lecteur retiré. Calcul : ~9 ms par champion (37 s pour les 4 060), donc ~50 ms pour la fiche d'un actif.
- D8 : la cible la plus lue (^VIX à 10 jours) compte 77 lectures du holdout ; la frise se lit en 4 ms.
- D19 : la carte de régimes des 6 champions du VIX prend 35 s (chargement de la frame et HMM par run, 5 à 10 s chacun) : elle n'est
  demandée qu'à l'ouverture de son bloc (`lazy_block(..., on_open=true)`, nouveau dans `static/lazy.js`).

| Code | Verdict | Ce qui change |
|---|---|---|
| D1 | fait | bandeau « niveau de preuve » en tête de la page d'un run : PBO et son IC, DM unilatéral du holdout, lectures du holdout ; Sharpe déflaté et place dans l'ensemble de confiance (MCS) chargés après la page (`/fragments/run-evidence/{run}`) |
| D2 | fait | AUC du holdout corrigée du biais du gagnant (`champions.winner_bias`, ADR 0005) à côté du champion sur la fiche d'un actif et sur la page d'un run, quand plus d'un run a lu le holdout ; signalée quand elle ne bat plus le hasard |
| D3 | fait | page d'analyse, onglet calibration : une courbe de fiabilité par pli de test (5 tranches de même effectif) et le holdout en épais, sur le même graphique |
| D4 | fait | matrice de confusion 4×4 colorée par direction : exacte (vert), bonne direction mais mauvaise force (orange), mauvaise direction (rouge), avec légende |
| D5 | fait | histogramme des logits des partitions du PBO (rouge ≤ 0 : surapprentissage), à côté du PBO et de son IC ; calculé seulement pour la page complète (`with_logits`), le golden du pipeline ne bouge pas |
| D6 | fait | table de l'ensemble de confiance triée par perte moyenne, p du MCS, barre de perte, « indiscernable / distinguable » |
| D7 | fait | entonnoir des essais : présélectionnés → finalistes (ou essais de la grille) → essais d'Optuna → retenu, et compteur d'essais brut contre effectif |
| D8 | fait | frise des lectures du holdout de la cible (évaluation finale, diagnostic, duels, simulateur) avec le tableau des lectures, la ligne du run en gras (`stats.holdout_access_log`) |
| D9 | fait | carte de chaleur des Jaccard pli × pli des variables retenues (migration 0070 : `run_feature_stability.pairwise_json`, runs neufs) |
| D10 | refusé (ADR 0038) | aucune valeur SHAP par pli n'est gardée : la sélection ne garde que l'ordre des variables (`shap_order`) et les modèles des plis ne sont pas exportés. Un beeswarm demanderait de stocker les SHAP de chaque pli pendant le run (disque et chemin du golden) : à décider avant de l'écrire |
| D11 | fait | page de comparaison : clés de configuration qui diffèrent (YAML d'une ligne par run), et pour deux runs le diff unifié des YAML complets (`tracking/config_diff.py`) |
| D19 | fait | fiche d'un actif : carte de régimes de chaque champion (calme / normal / stress du HMM filtré), bonne direction avec intervalle de Wilson, effectif et écart au taux de base, chargée à l'ouverture |
| D48 | fait | coût de calcul d'un run : temps CPU de l'invocation, cœurs occupés en moyenne et mémoire de pointe du processus (migration 0069, `core/compute_cost.py`), sous les durées des étapes ; « non mesuré » pour les runs antérieurs |

## Paquet 11 : détail

`/simulate` est le simulateur d'ordres : la courbe de capital, la sensibilité aux coûts et la distribution des opérations (D14, D16, D39)
vivent dans le laboratoire de stratégies (`/strategies`), qui avait déjà le graphique sous l'eau, la courbe de sensibilité aux coûts et
la durée du plus long creux. D15 manquait aux fonds : il y est ajouté.

Mesure sur la vraie base (lecture seule, 2026-12-08) : le bloc « cours et signaux » (D31) se construit en 0,3 à 1,7 s selon l'actif
(frame du champion gardée 3 minutes par `analysis.registry`).

| Code | Verdict | Ce qui change |
|---|---|---|
| D14 | fait | laboratoire, onglet robustesse : la courbe Sharpe / multiplicateur de coûts porte deux repères verticaux, les coûts actuels (×1) et le point mort (`breakeven_sharpe`) |
| D15 | fait | panneau d'un fonds : durée du plus long drawdown, du sommet au retour au-dessus, en jours calendaires (`fund.kpis`, `longest_dd_days`) |
| D16 | fait | laboratoire, onglet opérations : histogramme des rendements par opération et diagramme quantile-quantile contre la loi normale, avec asymétrie, excès de kurtosis, p de Jarque-Bera et part au-delà de 3 écarts-types (`strategylab.metrics.trade_distribution`, à partir de 8 opérations) |
| D31 | fait | fiche d'un actif : cours sur 260 séances avec une flèche par signal du champion (haut / bas), son point de sortie à l'horizon et son issue (juste, faux, en attente) ; signaux réels (`live`) sinon ceux du holdout ; horizon au choix (`/fragments/price-signals/{symbol}`, `webapp/price_signals.py`) |
| D32 | fait | page d'analyse, onglet nuage P(hausse) / rendement : régression isotone en surimpression (`sec_predict._isotonic`) |
| D36 | fait | bloc corrélation d'un fonds : poids et part du risque de chaque ligne ouverte (contributions au risque d'Euler, poids signés, covariance de Ledoit-Wolf sur au moins 120 séances communes), barres empilées et tableau (`fund_visuals.risk_shares`) |
| D39 | fait | laboratoire, onglet performance : capital avant frais en pointillés sous le capital net (`series.equity_gross`) |
| D49 | fait | page d'un compte du patrimoine, comparaison au fonds : écart mois par mois (barres) et erreur de suivi annualisée, à partir de 3 mois (`wealth.vs_fund.monthly_gap`) |

## Paquet 12 : détail

Mesures sur la vraie base (lecture seule, 2026-12-08) : santé statistique 1,0 s (606 cibles dans la famille directionnelle, 583 avec une
p-value, 102 sous 0,10 sans correction pour 58 attendues du hasard, 22 découvertes BH, pi0 de Storey ≈ 0,97 ; famille alpha : 12 cibles,
aucune découverte) ; audit de fuite 0,14 s (194 cibles, 108 séries ; motifs : 6 629 ALFRED, 1 472 publication FRED, 55 audit de
corrélation, aucun retrait) ; courbes macro 0,66 s ; corrélations dynamiques 4,8 s pour 8 actifs sur 3 ans (chargées à l'ouverture du
bloc, gardées une heure) ; intervalle de l'ETA disponible pour 143 signatures de run sur 343 (médiane ×0,76 à ×1,32 du reste estimé).

| Code | Verdict | Ce qui change |
|---|---|---|
| D18 | fait | page « Santé statistique » (`/sante-statistique`, menu Suivi) : m de BH, p-values, découvertes BH contre l'attendu du hasard, pi0 de Storey, histogramme des p-values (plat sous H0), cibles retenues ; familles directionnelle et alpha séparées ; essais cumulés (`tracking/stat_health.py`, aucun calcul nouveau sur les modèles) |
| D21 | fait | rapport autonome d'un run : bouton « PDF » (`?print=1`) qui ouvre le rapport dans l'onglet et lance l'impression une fois les graphiques tracés (feuille `@media print` déjà là depuis le 24/11) |
| D22 | fait | le rapport hebdomadaire (A16, existant, PDF sur /sante) gagne « Nouveaux champions » (premiers champions et challengers vainqueurs de la semaine) et « Dérive » (ruptures après l'entraînement, variables au-delà de leur PSI, challengers en ombre) |
| D23 | fait | `webapp/numfmt.py`, seule source du format des nombres (français : U+202F entre milliers, virgule, U+00A0 avant % et €) ; filtre `num` pour tous les gabarits ; `eur`, `pct`, `qty` y délèguent à sortie identique ; le nombre de `'%.Nf' \| format` des gabarits ne peut plus que baisser (182) ; écarts restants dans KNOWN_ISSUES |
| D24 | fait | Réglages : case « palette pour daltoniens » (bleu / orange au lieu de vert / rouge, contrastes AA vérifiés sur les deux thèmes) ; les graphiques se redessinent au changement |
| D25 | déjà fait | la palette Ctrl+K existe depuis le 25/11 (AM13) : pages, actifs, runs et vocabulaire |
| D26 | fait | temps restant d'un run avec son intervalle à 80 % (10e et 90e centiles des runs comparables, à partir de 5 runs ; `eta.spread_ratios`) |
| D27 | fait | /sante : frise de la file (run en cours puis runs en file, bout à bout, durée attendue ou médiane des connues), runs du réentraînement automatique marqués, budget hebdomadaire consommé |
| D33 | fait | page Macro : structure par terme du VIX (9 j, 30 j, 3 mois ; contango / backwardation) et courbe des taux américains de 1 mois à 30 ans, aujourd'hui, il y a un mois et un an, écarts 10 ans - 2 ans et 10 ans - 3 mois (`webapp/macro_curves.py`, lac local seulement) |
| D34 | fait | page « Audit de fuite » (`/audit-fuite`, menu Données) : séries retardées ou retirées par la garde d'alignement, par mécanisme, avec la corrélation de rang ; vue par cible (`tracking/leak_audit.py`, sur `data_quality_issue`) |
| D35 | fait | Portefeuille : carte des corrélations conditionnelles DCC entre 8 cibles (au choix, 10 au plus), une date par semaine sur 3 ans, curseur de date (`webapp/dcc_map.py`, `dcc.correlation_path`) |
| D37 | fait en partie | lecture de /predictions sur téléphone (colonne des actifs figée, cases resserrées sous 640 px). L'accès depuis le réseau local n'est PAS ouvert : `PATRICK_EXTRA_HOSTS` existe déjà, mais l'appli reste sur 127.0.0.1 : pas d'authentification (ADR 0038) |
| D40 | fait | fiche d'un actif : pastille de fraîcheur (date de la dernière barre, retard en jours ouvrés ; avertissement au-delà de la fenêtre de publication, erreur au-delà de 4 fois) |
| D42 | reporté au paquet 17 | la page des hypothèses dépend du pré-enregistrement (I44), prévu au paquet 17 |
| D43 | fait | export des prédictions d'un essai en Parquet (types conservés) à côté du CSV, essai au choix (`?trial=`) ; liens sur la page d'un run et dans l'analyse. Seul l'essai retenu garde ses prédictions |
| D44 | fait | Exploration : squelette de chargement pendant le calcul d'une étude (Analyse et page d'analyse d'un run en avaient déjà un) |
| D45 | fait | l'aide « ? » (existante) récapitule aussi les touches des composants : graphiques, onglets, lignes de tableau, vue partagée, palette |
| D46 | fait | job de captures de la CI : audit axe-core de chaque page principale à 1280 px (`accessibilite.md` dans l'artefact, colonne « axe » du rapport), informatif comme les captures |
| D50 | fait | accueil : les 3 actions les plus urgentes en tête (erreurs, puis avertissements, puis la plus large), le reste replié |

## Paquet 13 : détail

Mesures (2026-12-09, machine chargée par la suite de tests ; à refaire au repos pour les durées) : import de l'interface 5,9 s -> 3,4 s,
aucune des grosses bibliothèques (scipy, statsmodels, scikit-learn, yfinance, torch, lightgbm, catboost, xgboost, shap, optuna, arch)
chargée au démarrage ; profil tiny walk-forward : 5 plis préparés relus sur 8 demandes, 5 pools par coupure relus sur 8 ; écriture d'un
candidat 2,9 à 4,0 ms, dont 0,7 à 1,1 ms de validation ; vraie base (lecture seule) : 6 140 runs dont aucun archivé, 1 082 runs terminés
remplacés depuis plus de 30 jours, 51,4 M prédictions `test`, 1,4 M `holdout`, 0,12 M `live`.

| Code | Verdict | Ce qui change |
|---|---|---|
| A1 | fait | études Optuna en parallèle (`PATRICK_TUNING_JOBS`, défaut 1 = code d'origine) : chaque processus enregistre ses essais par sa propre connexion (comptage F03 inchangé, interruption comprise), schéma d'`optuna.db` créé dans le parent, essais réglés réévalués dans le parent dans l'ordre ; artefacts identiques au séquentiel sur le profil tiny à deux études |
| A2 | à mesurer | chronométrer `PATRICK_SCAN_JOBS` demande une machine au repos (la mesure de 1538 s était faussée par un autre run) : commande dans NEXT_STEPS |
| A3 | fait | les plis préparés (`_FoldContext.prepare`) sont gardés dans un cache borné en octets (`pipeline/mem_cache.py`, 15 % de la mémoire libre entre 256 Mo et 2 Go, `PATRICK_RUN_CACHE_MB`) ; une demande sans références réutilise la préparation complète |
| A4 | fait | pools paramétriques : défaut 2 processus quand le réglage n'a jamais été touché et qu'il reste au moins 4 Gio libres (sinon 1) ; un réglage explicite ou `PATRICK_PARAMETRIC_JOBS` prime. Mesuré le 2026-11 : -48 % sur l'étape, résultats identiques. Validé tel quel (ADR 0038) |
| A5 | à mesurer | jobs = 3 ou 4 pour les pools paramétriques, threads BLAS fixés : même condition qu'A2 |
| A18 | fait | progression d'un run poussée en Server-Sent Events (`/api/runs/{id}/status/stream`, `webapp/run_stream.py`) : le job n'est relu que si `PRAGMA data_version` a bougé (ou toutes les 5 s pour le temps écoulé), l'état n'est envoyé que s'il change ; sans `EventSource` ou si le flux tombe, la page revient à l'interrogation toutes les 1,5 s |
| A19 | mesuré, écarté | regrouper les écritures d'un pli en une transaction gagne 35 à 60 ms par pli de 54 candidats, quand un pli dure des dizaines de secondes (< 0,5 %) ; on garde la validation au fil de l'eau (rien de perdu à l'interruption, verrou d'écriture court pour l'interface) |
| A20 | fait en partie (après le paquet 17) | `webapp/routes/queue.py` (file d'attente, 11 routes), `routes/macro.py` (page Macro, 6 routes), `routes/phase9.py` (3 routes) sortis d'`app.py` (3 191 → 2 986 lignes), enregistrés à la place d'origine : table des routes identique, ordre compris ; `pipeline/dm_tests.py` (tests de Diebold-Mariano contre les baselines) sorti d'`engine.py` (2 874 → 2 769), réexporté. La suite est freinée par les tests : 120 remplacements (`monkeypatch.setattr`) visent des noms d'`engine` (`ingest` 46 fois, `_evaluate_holdout`, `_tune_one`, `_FoldPoolBuilder`, les constructeurs de variables...) ; déplacer ces fonctions casserait ces remplacements en silence, il faut d'abord les faire viser le module de destination |
| A30 | fait | les pools par coupure du scan (`_FoldPoolBuilder`) passent du dictionnaire sans limite au même cache borné ; statistiques des deux caches en fin de run (`[CACHES]`) |
| A36 | déjà fait | le CPCV passe par `_select` et le cache des ordres SHAP depuis le 2026-11-24 |
| A37 | fait (option) | élagueur Optuna au choix (`tuning.pruner` : `median`, défaut inchangé, ou `hyperband`) ; le hachage d'un run reste le même avec le défaut. Gain non mesuré [S] |
| A48 | fait | imports paresseux (`core/lazy.py`) : yfinance, scipy et ses sous-modules, les modèles profonds et les modules lourds des pages Économétrie et Exploration ne se chargent qu'au premier usage ; test qui l'impose (`tests/repo/test_startup_imports.py`) |
| A49 | fait | rétention : `patrick storage archive-predictions --archived-runs` met toutes les prédictions d'un run archivé (sauf `live`) dans son Parquet puis les retire de la base ; `--superseded-older-than N` ne garde que le meilleur essai des runs remplacés depuis plus de N jours ; champions et ombres jamais touchés, `--dry-run` et `--restore` comme avant |

## Paquet 14 : détail

Constats sur les vrais snapshots (lecture seule, 2026-12-11) : ^GSPC a une ligne au cours recopié le 4 juillet, à Thanksgiving, au
MLK Day et au Labor Day (jours où une autre place de l'univers cote) ; ^FCHI et MC.PA le 1er mai, le lundi de Pâques et le 26 décembre.
Les cours ajustés de Yahoo sont négatifs pour AF.PA (257 séances, 2004-2005) et 000660.KS (778 séances, 2000-2002), deux cibles de runs.
Sur 400 snapshots récents : aucun doublon de date, aucun index non trié, aucune valeur infinie.

| Code | Verdict | Ce qui change |
|---|---|---|
| A17 | fait | délais des tests web lents rapportés à la vitesse mesurée de la machine (étalon au premier appel, au plus ×4) au lieu de 240 s fixes |
| A31 | fait | copie disque des séries FRED de l'Exploration et de la page Macro : relue un jour, secours hors ligne jusqu'à 7 jours |
| A32 | fait | version d'ingestion 1 (runs neufs) : une série cotée, cible comprise, commence après son dernier cours négatif ou nul (hors contrats à terme), signalé `prix_non_positif` ; contrôle explicite plutôt que pandera (pas de dépendance de plus, les autres contrôles du schéma - dates triées, sans doublon, finies - ne trouvent rien sur les vraies données) |
| A33 | déjà fait | le seuil de la garde d'alignement est statistique, `max(0,10 ; 5 / racine(n))`, depuis l'ADR 0007 |
| A39 | fait | version d'ingestion 1 : seules les séances de la cible restent (cible Yahoo) ; la valeur d'une variable un jour férié de la cible passe à sa séance suivante. Hors du hachage tant que la version vaut 0, marquée dans la version du cache des snapshots |
| A41 | fait (option) | la copie hors site est bien chiffrée (AES-256-GCM, testée) ; mais le patrimoine partagé entre PC partait en clair sur le Drive (`wealth-<pc>.db.gz`) : chiffré avec `PATRICK_SYNC_PASSPHRASE`, la copie en clair est retirée du dossier. **À poser par Léon sur les deux PC** |
| A42 | fait | test : une base aux schémas 1, 25 et 50 est sauvegardée, restaurée, puis migrée jusqu'à la dernière version avec ses lignes, et passe les contrôles d'une sauvegarde |
| A43 | fait | copies en conflit des fichiers communs du partage (« manifest (1).json », « manifest-PC2.json », « conflicted copy ») retirées et signalées ; leur contenu revient par la republication de leur PC (test) |
| A45 | fait | la mise à jour lit le `requires-python` de la nouvelle version avant tout changement (entraînement compris) et se reporte avec un message si le Python du PC ne convient pas |

## Paquet 15 : détail

| Code | Verdict | Ce qui change |
|---|---|---|
| I2 | fait | `OrdinalLogit` (Frank et Hall : K-1 logistiques P(y > k), probabilités monotones), proposé à côté de la logistique, jamais coché ; version « valeur exacte » : ridge |
| I8 | fait (option) | `validation.label_method = "triple_barrier"` : première barrière touchée (± une volatilité de l'horizon), ramenée aux 4 classes ; cible brute seulement ; écart avec le jugement live documenté |
| I11 | fait (option) | demi-spread de Corwin-Schultz du jour (médiane sur 21 séances, plancher = spread saisi) dans le simulateur (`liquidity_spread`, médiane / 95e centile / max affichés) et le RL (`rl.liquidity_spread`) |
| I12 | fait | `futures_rolls.back_adjusted` (ratio ou écart) et `patrick audit futures-rolls --export` ; l'entraînement garde la série brute |
| I21 | fait (option) | `validation.regime_method = "hmm"` : état le plus probable d'un HMM gaussien à 3 états, filtré, ajusté sur l'entraînement ; `hmm_filtered_states` factorisé (la variable `hmm_filtered_stress_prob` inchangée) |
| I26 | mesuré | `analysis/vol_forecast.py` : log σ futur, HAR-RV, persistance, LightGBM, QLIKE hors échantillon (`patrick audit vol-forecast`). HAR gagne ; LightGBM perd partout. Pas de cible dans le pipeline (décision du 2026-11-02 suivie) |
| I27 | fait (option) | objectif « valeur exacte » : `models.value_distribution = "quantile"`, 19 quantiles LightGBM (5 % à 95 %), probabilités et intervalle propres à chaque ligne (live compris) |
| I28 | mesuré | `research/global_model.py`, `patrick audit global-model` : un modèle par groupe (code de l'actif en variable) contre un par actif, coupure par date commune ; aucun gain mesuré sur trois groupes |
| I42 | fait | « secteur » comme benchmark d'une cible alpha : ETF SPDR du secteur (actions américaines) |

## Paquet 16 : détail

| Code | Verdict | Ce qui change |
|---|---|---|
| I19 | fait (option) | `selection/mda_cluster.py` : importance par permutation de grappes de variables corrélées (méthode de sélection `mda_cluster`) |
| I20 | fait (option) | `selection/knockoff_select.py` : knockoffs gaussiens, seuil au taux de fausses découvertes visé (méthode `knockoff`) |
| I29 | fait (option) | `features/cross_section.py` : rangs de momentum (21, 63, 252, 12-1) et de volatilité 63 j de la cible parmi les actifs de sa classe (`features.enable_cross_sectional_features`) ; case du formulaire de lancement, décochée (ADR 0038) |
| I30 | fait (option) | `features/macro_surprise.py` : surprise de chaque publication américaine contre la moyenne de ses 12 variations précédentes, en écarts-types (`features.enable_macro_surprise_features`) |
| I31 | fait (option) | `data/sources/cftc_source.py` + `features/cot.py` : positionnement net des non-commerciaux, écart à 3 ans, variation sur 4 semaines, à sa date de publication (`features.enable_cot_features`) |
| I45 | fait | stabilité de l'ORDRE des variables entre plis (Spearman moyen et entre plis consécutifs), affichée sur la page d'un run |
| I46 | fait (option), mesuré | `models/temporal_bagging.py` : N fenêtres de départ, probabilités moyennées (`models.temporal_bags`). Mondes nuls : −14 % sur l'écart de Brier à la baseline, toujours pire qu'elle |
| A13 | non faisable | réajustement CPCV des variables paramétriques : filtres récursifs sur un entraînement troué (voir KNOWN_ISSUES) |
| A14 | déjà fait | seuils et régimes par combinaison CPCV depuis le 24/11 (`validation.cpcv_thresholds_per_combo`) ; KNOWN_ISSUES mis à jour |
| A21 | fait | mode déterministe de torch pendant l'ajustement, test au bit près pour les 5 architectures |
| A22 | fait (runs neufs) | lignes à contexte approché hors des mesures de pli des réseaux à fenêtre (`models.deep_skip_context_rows`) |
| A23 | déjà fait | poids d'unicité transmis à `deep.py` (perte pondérée) et testés |
| A25 | vérifié | même graine sur tous les plis, voulu |

## Paquet 17 : détail

| Code | Verdict | Ce qui change |
|---|---|---|
| I25 | fait, mesuré | `validation/model_set.py` : moyenne des P(hausse) des modèles de l'ensemble de confiance (MCS) contre le champion seul, `patrick audit mcs-ensemble`. 15 paires, 5 avec un MCS d'au moins 2 modèles : Brier médian −0,0042 (mieux dans 60 %), AUC médiane −0,0062 (mieux dans 40 %). Non concluant, non branché dans le fonds |
| I32 | fait | `patrick reproduce RUN` rejoue un run sur son snapshot dans un dossier neuf et compare tables et empreintes (`tracking/reproduce.py`) |
| I33 | fait | `simulate/portfolio.py`, `patrick simulate-portfolio` : portefeuille de plusieurs essais, poids HRP / ERC / égaux revus tous les 21 jours sur la covariance passée des actifs, coût des révisions, DSR compté sur toutes les familles réunies |
| I34 | fait, mesuré | `relaunch_stats.alerts_backtest`, `patrick audit alerts` : 151 relances sur alerte gagnantes sur 352 duels tranchés (42,9 %, IC 38–48 %) contre 25,0 % pour les duels lancés sans alerte (722 sur 2 893). Les seconds comptent les runs neufs, qui affrontent souvent un champion déjà bon : l'écart n'est pas un effet causal pur |
| I36 | fait, mesuré | `live_record.forward_test`, `patrick audit forward` : 2 699 champions jugés en réel après leur promotion, 1 737 avec au moins 20 jugements ; réussite médiane 0,515 contre 0,517 de hausses (base), Acc_dir holdout médiane 0,512 ; 52 037 jugements ; 1,1 % significativement sous le hasard |
| I41 | fait (option) | `SimParams.meta_sizing` : taille des positions par la probabilité du méta-modèle (2Φ(z)−1, López de Prado). `patrick simulate <essai> --meta-sizing` et `simulate-portfolio --meta-sizing` ; pas dans les fonds tant que ce n'est pas mesuré (ADR 0038) |
| I43 | fait | `patrick/client.py` : client Python de l'API (runs, essais, prédictions, équité, analyse, hypothèses) |
| I44 + D42 | fait | pré-enregistrement d'une hypothèse au lancement (métrique, comparateur, seuil, hors hachage), page `/hypotheses` avec le verdict sur le holdout |
| I49 | fait | `patrick diff-runs A B` : configuration, variables, métriques et désaccords de prédiction entre deux runs |
| I50 | fait | `patrick dossier` / `dossier-verify` : dossier de validation JSON d'un champion (promotion, holdout, DM, PBO, DSR, MCS, test réel, duels, lectures du holdout), empreinte SHA-256 |
| A15 | fait | `patrick/constraints-windows-py312.txt` : versions de ce PC (celles de la suite complète), appliquées par l'installateur et la mise à jour de l'appli sous Windows et Python 3.12 seulement ; régénéré par `constraints-regen` |
| A34 | mesuré | `research/target_sensitivity.py`, `patrick audit target-sensitivity`, bornes de classe paramétrables (`TargetSpec.class_quantiles`, défaut inchangé). 24 cibles x 2 horizons, modèle logistique fixe : aucun écart d'AUC au-delà de 0,01 (bande plate 0,20 : +0,0007 en moyenne, 0,30 : +0,0002, bornes 20/80 : −0,0001). Le modèle fixe est au hasard (AUC médiane 0,4995) : la mesure dit que l'étiquette ne change pas l'apprentissage, pas qu'un signal y résisterait |
| A40 | mesuré | `validation/one_se_cost.py`, `patrick audit one-se` : choix sur les 4 premiers plis, jugé sur le 5e, sur 1 238 tableaux de balayage (1 118 choix). La règle 1-SE ne change le choix que 5 fois (0,45 %) ; écart moyen sur tous les choix −0,00008 d'AUC. Coût nul en pratique, gain non démontré |
| A44 | fait | `core/numeric.NUMERICAL_ERRORS` : les filets des ajustements (EGARCH, HMM, ARIMA), du compte des réajustements de variance, des essais effectifs du DSR, de la garde « pire que la baseline » du duel, du contrôle de réajustement et du COT n'avalent plus qu'erreurs numériques, de base ou de réseau ; un défaut du code remonte |
