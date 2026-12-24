# Récompense, scénarios par blocs et épisodes groupés en RL : trois petites mesures (2026-12-23)

Le RL (apprentissage par renforcement) entraîne un agent à choisir une position chaque jour. Essais bornés à quelques minutes de calcul, hors
de l'application, sans rien enregistrer dans la base. Rien ici n'est un conseil d'achat ou de vente.

## 1. Le réglage commun

Trois cibles : S&P 500 (`^GSPC`), EUR/USD (`EURUSD=X`) et or (`GC=F`), cours quotidiens Yahoo déjà présents dans PATRICK, de janvier 2005 à
décembre 2026. Douze variables calculées sur le seul cours (rendements passés, volatilité, écart aux moyennes, recul depuis le plus haut) et non
le jeu complet de PATRICK. PPO, 2 plis, 2 graines, 15 000 pas d'entraînement par pli et par graine, 8 épisodes avancés ensemble, repli sur
acheter-garder coupé, frais par défaut. Environ 2 866 séances jugées par cible, jamais vues à l'entraînement. Seul le réglage testé change d'une
ligne à l'autre.

Le Sharpe rapporte le gain à son irrégularité. L'écart est apparié (mêmes jours) et son intervalle à 90 % vient d'un tirage par blocs.

| Cible | Acheter-garder | Récompense actuelle | Sharpe différentiel (QT44) | Écart [90 %] | Blocs remélangés (QT45) | Écart [90 %] |
|---|---|---|---|---|---|---|
| S&P 500 | 0,72 | 0,63 | 0,57 | −0,07 [−0,32 ; +0,24] | 0,49 | −0,14 [−0,39 ; +0,14] |
| EUR/USD | 0,01 | −0,02 | 0,12 | +0,14 [−0,14 ; +0,40] | 0,03 | +0,05 [−0,24 ; +0,31] |
| Or | 0,72 | 0,79 | 0,67 | −0,12 [−0,29 ; +0,06] | 0,55 | −0,25 [−0,56 ; +0,08] |

## 2. Récompense par Sharpe différentiel (QT44)

La récompense existait déjà (`reward = "dsr"`, Moody et Saffell). Comparée à l'actuelle (croissance au-delà d'acheter-garder), elle fait moins
bien deux fois sur trois et aucun écart n'est établi : tous les intervalles contiennent zéro. **La récompense par défaut ne change pas.**

## 3. Entraînement sur blocs remélangés (QT45)

L'agent apprend sur une histoire quatre fois plus longue, faite de blocs de 20 séances en moyenne tirés dans la seule partie apprise ; il est
jugé sur l'histoire réelle. Moins bien deux fois sur trois, aucun écart établi. **Livré désactivé** (`train_scenarios = "history"`).

## 4. Épisodes avancés ensemble (OP37)

8 192 pas d'entraînement sur le S&P 500, un processus, PC chargé à 65 % par ailleurs, une mesure par case :

| Épisodes ensemble | Décision chaque jour | Décision tous les 5 jours |
|---|---|---|
| 1 (actuel) | 14,5 s | 11,3 s |
| 8 | 5,7 s | 5,7 s |
| 32 | 4,8 s | 5,4 s |

Deux à deux fois et demie plus rapide à 8. Chaque épisode suit exactement la mécanique d'origine (test barre par barre), mais l'agent obtenu n'est
pas le même : chaque mise à jour mélange plusieurs époques. **Livré désactivé** (`n_envs = 1`) ; l'effet sur la qualité n'a pas été mesuré.

## 5. Limites

- Budget de moitié (15 000 pas contre 30 000), 2 graines contre 3, 2 plis contre 4, variables réduites : un petit écart passerait inaperçu.
- Chaque variante compte comme un essai dans le Sharpe déflaté du tableau (5 essais pour le S&P 500, 4 pour l'EUR/USD, 6 pour l'or, runs déjà
  faits compris). Ces essais ne sont pas dans la base : les prochains runs ne les compteront pas d'eux-mêmes.

## 6. Refaire la mesure en grand

Avec les variables complètes et le budget normal, une fois le PC libre (plusieurs heures à prévoir ; la durée n'a pas été mesurée) :

```powershell
python -m patrick.rl.experiments recompense --targets ^GSPC EURUSD=X GC=F --steps 30000
```

```powershell
python -m patrick.rl.experiments scenarios --targets ^GSPC EURUSD=X GC=F --steps 30000
```
