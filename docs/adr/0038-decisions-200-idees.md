# ADR 0038 — Décisions laissées en suspens par les 200 idées

Date : 2026-12-11. Statut : acceptée. Léon a délégué ces décisions le même jour (« utilise ton propre jugement »). Chacune
s'appuie sur une mesure déjà faite par les paquets (`docs/historique/suivi-200-idees.md`).

## Ce qui change

| Décision | Choix | Pourquoi | Code |
|---|---|---|---|
| C27 : rendre DeLong décisif dans le duel | **Oui**, test unilatéral à 5 %, seulement pour un duel joué sur l'AUC et seulement quand DeLong est calculable | A24 (`validation/duel_noise.py`) : à talent égal, le challenger gagnait **48 à 51 %** des duels ; avec DeLong décisif, **4 à 5 %**. Les AUC médianes sont proches de 0,50 : sans ce test, la plupart des changements de champion se jouaient dans le bruit | `pipeline/champion_duel.py` (`DELONG_ALPHA`, `delong_gate`, `RULE_DELONG`) |
| I35 : promotion automatique d'une ombre | **Oui**, si l'ombre est nettement meilleure en réel | Le holdout a servi à choisir ; seul le réel juge des données jamais vues. Le verdict `shadow_ahead` demande déjà 30 appels indépendants et un McNemar exact sous 5 %. On ajoute : un Brier de P(hausse) pas pire que celui du champion de plus de 0,005 | `tracking/champions.py` (`promote_ahead_shadows`, `RULE_SHADOW_LIVE`), `live/refresh.py::promote_shadows`, `scripts/daily_predict.py` (après les signaux des ombres), migration 0071 |
| Méthode de calibration par défaut (paquet 7) | **Température**, préremplie dans le formulaire et dans la relance « calibrer » du conseiller | C'est la seule méthode mesurée qui ne dégrade pas le Brier de P(hausse) sur les 67 à 135 lignes de calibration d'un pli. L'isotone le dégradait de +0,005 à +0,020 et rendait des probabilités nulles (log-loss infinie). Le duel se juge sur ce Brier | `config/defaults.py` (`DEFAULT_FORM_CALIBRATION_METHOD`), `webapp/forms.py`, `tracking/retrain_advisor.py` |
| I29, I30, I31 : variables du paquet 16 dans l'interface | **Proposées décochées** dans le formulaire de lancement | Aucune n'est mesurée sur la base : les activer d'office ajouterait du calcul et des essais sans preuve de gain. Les cocher permet maintenant de les mesurer sans écrire de YAML | `config/defaults.py` (`OPTIONAL_FEATURE_FLAGS`), `webapp/forms.py`, `templates/launch_base.html` |
| I41 : taille par le méta-modèle dans le simulateur | **Option de ligne de commande**, pas dans les fonds | Ce n'est pas mesuré. `patrick simulate <essai> --meta-sizing` et `simulate-portfolio --meta-sizing` permettent de le mesurer d'abord | `cli.py` |

Détails des deux règles du duel :

- Une victoire « dans le bruit » laisse le titre au champion. Le challenger est gardé en **ombre** (I35) : il est alors jugé sur
  l'avenir et, s'il fait nettement mieux en réel, il est promu. Le holdout ne décide donc seul que d'un écart significatif ; un
  écart plus petit se tranche en réel.
- Un champion nettement sous le hasard en réel perd toujours son titre, même face à une victoire dans le bruit (règle d'avant,
  `live_record.failing`).
- Quand DeLong n'est pas calculable, la règle d'avant s'applique. C'est le cas sans P(hausse) ni dates de holdout, et sous
  `forecast_tests.MIN_BLOCKS` = 15 blocs indépendants. Exemple : à 63 jours, 15 mois de holdout ne font que 5 blocs. Bloquer ces
  horizons figerait leurs champions pour toujours, car une ombre y attendrait des années ses 30 appels indépendants.
- Réglages machine (`~/.patrick/settings.json`) : `duel_delong_alpha` (0 = règle d'avant) et `shadow_auto_promote` (faux = l'ombre
  reste informative).
- À la promotion, l'ancien champion est archivé (`replaced_champion`, le bilan de l'ombre dans `duel_json`) puis élagué, comme après
  un duel. L'ombre reprend sa propre référence de dérive, gardée quand elle est passée en ombre (migration 0071). Une ombre d'avant
  cette version n'en a pas gardé : la cellule reste alors sans référence jusqu'à son prochain run, jamais avec celle de l'ancien
  modèle.
- La frise des champions (D41) affiche « détrôné : son ombre, nettement meilleure en réel (McNemar p = …) ».

Le schéma garde `calibration_method = "isotonic"`. La méthode entre dans le hachage : changer le défaut du schéma changerait
l'identité de toute configuration non calibrée (fichiers YAML, tests de référence). Un run enregistré garde sa méthode ; relancer un
run non calibré propose la température.

## Ce qui ne change pas

| Décision | Choix | Pourquoi |
|---|---|---|
| A9 : `n_wf_folds` 5 → 6 | **Non** | +20 % de calcul sur chaque run, alors que les nuits sont déjà longues. Ça changerait aussi le découpage, donc l'historique comparable du PBO repartirait de zéro. Tout ça pour un diagnostic qui ne décide de rien. Le PBO fiable existe déjà : celui du CPCV (6 chemins dès un run, `pbo_for_target_cpcv`). Le PBO walk-forward reste affiché « non fiable » sous 6 blocs |
| C37 : retirer `trial.category` | **Non** | Il faudrait reconstruire la plus grosse table après `prediction`, pour aucun gain fonctionnel |
| C38, C39 : retirer la plomberie conservée et `research/phase9.py` | **Non** | Gardés volontairement (KNOWN_ISSUES « Plomberie future volontaire », décision du 2026-08-11). A20 n'a fait que déplacer les routes de phase 9. **Révision proposée le 23/12/2026** par la PR 222 (ménage du code mort), acceptée si Léon la fusionne : le moteur de stratégie et l'exécution simulée de `research/phase9.py` sont retirés (`simulate/`, `strategylab/` et `fund/` font ce travail) ; la classification de régime, les routes et les fonctions de `db.py` restent |
| D37 : ouvrir l'appli au réseau local | **Non** | L'appli n'a pas d'authentification. Elle donne accès au patrimoine, aux fonds réels, au lancement de runs et aux réglages. Le Wi-Fi d'un domicile n'est pas un périmètre de confiance. L'appli reste sur `127.0.0.1`. La lecture sur téléphone passe par un accès distant authentifié, s'il est mis en place un jour |
| D10 : garder les SHAP de chaque pli | **Non** | Il faudrait les écrire sur disque pendant chaque run, et changer le chemin des tests de référence, pour un graphique rarement ouvert. La stabilité des variables entre plis est déjà mesurée (Jaccard pli × pli, D9) |
| A4 : 2 jobs paramétriques par défaut | **Validé tel quel** | Mesuré : −48 % sur l'étape, résultats identiques. Le défaut ne s'applique que si le réglage n'a jamais été touché et qu'il reste au moins 4 Gio libres |
| A41 : phrase de chiffrement du patrimoine partagé | **À poser par Léon**, sur les deux PC | C'est un secret : il ne doit être ni généré ni stocké par l'assistant. Sans danger si un PC l'a avant l'autre : le PC sans phrase signale le fichier chiffré et ne le fusionne pas, rien n'est perdu |
| I26 : volatilité comme cible | **Non branchée** | HAR gagne, LightGBM perd partout (QLIKE hors échantillon) ; décision du 2026-11-02 suivie |
| I25 : moyenne de l'ensemble de confiance (MCS) dans le fonds | **Non branchée** | Non concluant : Brier médian −0,0042 (mieux dans 60 % des cas), mais AUC médiane −0,0062 (mieux dans 40 %), sur 5 paires seulement |

## Conséquences

- Les champions changeront beaucoup moins souvent sur le holdout. Les ombres deviennent la voie normale pour qu'un meilleur modèle
  prenne le titre sur un petit écart. Le nombre d'ombres promues est affiché par `scripts/daily_predict.py` (« Ombre promue : … »).
- La décision C27 s'applique aux duels **à venir**. Les remplacements déjà faits dans le bruit restent, et la frise les marque
  toujours « dans le bruit ».
