# 25 familles de variables (FE1 à FE25) : ajoutent-elles quelque chose ?

## Protocole, fixé et commité avant la première mesure

- **Cibles (12)** : `^GSPC`, `^FCHI`, `AAPL`, `JPM`, `MC.PA`, `EURUSD=X`, `USDJPY=X`, `GC=F`, `CL=F`, `TLT`, `HYG`, `BTC-USD`.
- **Contexte** (marché, réseau, absorption, turbulence) : ces 12 séries et `^GDAXI`, `^FTSE`, `^N225`, `EEM`, `IEF`, `LQD`, `SI=F`, `HG=F`, `GBPUSD=X`
  et les neuf ETF sectoriels `XLK` à `XLB`. Chacune est retardée d'une barre quand sa clôture suit celle de la cible
  (`session_calendar.session_lag_days`, règle 2). Les barres haut/bas/volume d'une cible de change sont retardées d'un jour de plus : la
  barre `=X` datée d porte le cours du début de la journée d, son plus haut n'est donc pas connu à cette ligne.
- **Période** : cours depuis 2000, arrêtés au 30/09/2025. Les 15 derniers mois (la longueur du holdout de PATRICK) ne sont pas lus.
- **Étiquette** : signe du rendement à 5 et 20 séances.
- **Validation** : un pli par année de 2010 à 2025, entraînement sur tout le passé, purge de h séances, au moins 1 000 lignes d'entraînement.
- **Modèle** : régression logistique L2 (`C = 0,01`), variables standardisées sur l'entraînement et bornées à 5 écarts-types, manquants à la médiane
  d'entraînement. Aucun réglage n'est cherché.
- **Référence** : variables techniques, cycles longs et calendrier de PATRICK, calculés sur la cible seule. On mesure « référence + famille » moins « référence ».
- **Statistique principale** : écart d'AUC directionnelle, moyenné sur les cibles couvertes et les deux horizons. Une seule par code, donc 25 essais.
- **Intervalle** : bootstrap par blocs de 60 jours calendaires, mêmes tirages pour toutes les cibles (elles bougent ensemble), 2 000 tirages, modèles non réajustés.
  Intervalle à 95 % et p unilatérale tirée de l'erreur type ; correction de Holm sur 25.
- **Verdict** : *gardé* si p corrigée < 5 % ; *écarté* si la borne haute à 99,8 % (Bonferroni) est sous zéro ou si la famille existe déjà ; *sans avantage* sinon.
- **Descriptif seulement, ne décide de rien** : la même mesure avec un petit LightGBM, et une famille témoin de quatre colonnes de bruit persistant.
