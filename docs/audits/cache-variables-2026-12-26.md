# Cache des variables : empreintes, réussite, 32 bits, prolongement (26/12/2026)

Lot C des 70 idées : CO2, PR6, OP2, OP3, OP4. Mesures faites sur le PC de Léon, chargé par d'autres sessions : les durées sont indicatives,
les comptages et les écarts ne le sont pas. Le vrai cache et le vrai magasin de cours n'ont été que lus.

## CO2 : un correctif dans une variable sur option resservait l'ancien pool (corrigé)

La clé d'un pool contient l'empreinte de dix fichiers communs (`pool_cache._FEATURE_SOURCES`). Neuf options alimentent aussi le pool sans y
être : contexte des actions, contexte crypto, tension entre marchés, calendrier, rang parmi les pairs, COT, surprises macro, `fracdiff`, et
les variables texte (absentes de l'idée de départ).

**Décision.** Chaque option a son empreinte (`features/option_code.py`). Elle entre dans la clé :

- seulement si l'option ajoute vraiment des colonnes à ce run (contexte des actions : cible qui est une action) ;
- seulement pour le pool de base. Aucune de ces options ne touche le pool paramétrique, le plus long à refaire ;
- seulement si le code n'est plus celui du 26/12/2026 (`REFERENCE`). La clé d'aujourd'hui est donc celle d'avant : **aucun pool perdu**.

**Pourquoi la valeur de départ est sans risque.** L'historique git de chaque fichier a été relu depuis la création de l'option. Les seuls
changements sont des commentaires, une fonction de dépendances, une fonction retirée qui n'alimentait pas le pool, et l'accès réseau de
`cftc_source`. Exception : l'agrégation des nouvelles a changé le 23/12, mais aucun des 2 850 runs de décembre n'active les variables texte.
Les pools en cache valent donc ceux du code actuel.

**Ce qui aurait été perdu sans elle.** Échantillon au hasard de 5 849 des 32 184 pools (156,9 Go), en part des octets lus (28,95 Go) :

| Option | Pools de base lus | Part des octets | Rapporté au cache entier |
|---|---|---|---|
| Contexte des actions | 611 | 34,5 % | environ 54 Go |
| Calendrier | 399 | 18,9 % | environ 30 Go |
| Tension entre marchés | 30 | 3,6 % | environ 6 Go |
| Crypto, pairs, COT, surprises macro | 0 | 0 % | rien trouvé |

Un même pool peut porter plusieurs options : les lignes ne s'additionnent pas. `fracdiff` (méthode 3) : aucun des 2 850 runs de décembre.

**Règles.** Ne jamais mettre `REFERENCE` à jour : la clé redeviendrait celle des anciens pools. Un module neuf qui entre dans le pool sans
empreinte fait échouer `tests/features/test_option_code.py`. L'empreinte des explications SHAP (`live/explain.py`) suit la même règle.

**Limites.** Un commentaire modifié compte comme un changement de code. Restent hors de toute empreinte : l'assemblage dans `engine.py` et
`session_calendar.classify_asset_class`, qui choisit les pairs. `_features_payload` ne sert ni à l'identité ni à la reprise d'un run
(`_config_hash`, vérifié par un test) : seulement au cache disque et à la mémoire de passe.

## OP2 : prolonger un pool d'une barre (écarté)

Deux conditions sont nécessaires, et aucune n'est remplie.

1. **L'ancien cadre doit être le début exact du nouveau.** Sur 147 paires d'instantanés réels de jours consécutifs, 0 l'est : 69 n'ont pas
   les mêmes colonnes, 78 ont des valeurs passées révisées, dans 32 % des séries en moyenne.
2. **La dernière barre calculée sur une queue doit être identique au bit près.** Sur 5 séries et 29 variables chacune, avec une queue de
   4 000 barres, 89 valeurs sur 145 le sont ; avec 1 200 barres, 85. pandas tient ses moyennes et écarts-types glissants à jour de proche en
   proche depuis la première ligne : l'arrondi dépend de tout l'historique. Écart relatif maximal hors cycle long : 7e-10.

Il faudrait réécrire les fenêtres glissantes, donc changer les valeurs et vider tout le cache. Rien n'est gardé du prototype.

## OP3 : taux de réussite cumulé (fait)

Le worker (à chaque job) et la passe de prédictions ajoutent une ligne à `logs/feature_cache_stats.jsonl`. `patrick storage report` affiche
30 jours : part de pools relus par étape, heures de calcul, et lectures d'un pool resté plus d'un jour sans être lu. Ces dernières sont les
seules qu'un plafond plus bas ferait perdre. **Le plafond n'est pas ajusté** : il faut d'abord 30 jours de mesure.

## OP4 : cache en 32 bits (mesuré, à laisser éteint)

| Mesure | Résultat |
|---|---|
| Place, 17 pools de base | 139,4 → 83,3 Mo (−40 %) |
| Place, 12 pools paramétriques | 16,1 → 9,3 Mo (−42 %) |
| Modèle inchangé, variables arrondies : plus grand écart de P(hausse) | médiane 2,4 points, maximum 10,8 |
| Modèle réentraîné sur l'arrondi : écart moyen de P(hausse) | 1,5 point |
| Jours dont le sens prédit change | 4,8 % |
| AUC | +0,0008 en moyenne (de −0,010 à +0,013) |

17 petits XGBoost (60 variables tirées au hasard, 120 arbres, 4 classes, horizon 5, 20 % final) sur 17 pools réels ; ce ne sont pas les
champions de PATRICK, et l'échantillon visé était de 20. L'arrondi est infime, mais une valeur posée sur le seuil d'un arbre change de côté.
La qualité ne bouge pas en moyenne ; les signaux, si. Gagner environ 60 Go ne vaut pas de changer un signal sur vingt sans raison de marché.
La docstring du mode (« diffèrent à la septième décimale ») ne valait que pour les variables, pas pour les prédictions ; elle est corrigée.

## PR6 : remplacements à l'import (écarté pour l'instant)

`hurst_fast` et `kalman_fast` remplacent des fonctions de `spike.py` et `vol_models.py`, qui sont dans l'empreinte commune. Les
appeler directement oblige à modifier ces deux fichiers, donc à refaire tout le cache (157 Go), pour des valeurs identiques. CO2 ne vide rien :
l'occasion de « ne le vider qu'une fois » n'existe pas.

**Recommandation.** Le faire le jour où un vrai correctif touche `spike.py` ou `vol_models.py`, dans la même PR : y déplacer les versions
rapides, garder les versions d'origine dans les tests comme référence, et profiter du même changement pour neutraliser les fins de ligne
dans `pool_cache._feature_code_hash` (aujourd'hui, un même code en CRLF et en LF donne deux empreintes). D'ici là, les gardes en place
suffisent : la version rapide ne s'installe que si le code d'origine est celui contre lequel elle a été vérifiée.
