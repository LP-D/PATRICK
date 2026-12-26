# ADR 0053 — Premier jour compté, incertitudes élargies, une seule source pour les conventions

Date : 2026-12-26. Statut : proposée (PR à fusionner par Léon). Mesures : `docs/research/mesures-lot-a-2026-12-26.md`.

## Constat

- **CO1.** Une courbe `(1 + r).cumprod()` commence après le premier rendement. Une perte de 10 % le premier jour donnait une pire baisse
  nulle et un rendement annuel positif (`rl/metrics.summarize`). Le laboratoire de stratégies perdait de même les frais d'entrée.
- **QT1.** L'erreur-type du Sharpe déflaté supposait des rendements indépendants.
- **QT2.** L'intervalle de « Résultat réel » comptait chaque ligne comme indépendante, alors que les actifs bougent ensemble et que les
  fenêtres se recouvrent.
- **CO6, CO7.** Les vues de Black-Litterman venaient du dernier run calibré, champion ou non. `as_of` ne bornait pas les probabilités.
- **CO8, CO9.** 20 des 60 premiers signaux du résumé du matin avaient plus de 7 jours. Le classement par |P − 50 %| mettait en tête une
  « baisse » dont la P(hausse) dépassait 50 %.
- **PR3, PR4.** Les classes « hausse » (2, 3) et les 252 séances étaient recopiées dans une quinzaine de modules.

## Décision

1. `max_drawdown`, `cagr` et le résumé acceptent le capital de départ (`start`). Une courbe qui part déjà du capital, comme la valeur d'un
   fonds, se lit comme avant.
2. Sharpe déflaté et probabiliste : la plus grande des deux erreurs-types, indépendante et Newey-West (au moins h retards). `lags=0` rend
   la formule de l'article.
3. « Résultat réel » : intervalles par blocs de semaines ; sous 4 semaines, un jugement par horizon écoulé.
4. Black-Litterman : champion de la cible seulement. Avec `as_of`, rien de plus récent et aucune ligne reconstituée après coup.
   L'historique des titres n'existe pas : le champion lu est celui d'aujourd'hui.
5. Résumé du matin : signaux de 7 jours au plus, avec le nombre de champions écartés. Le sens reste celui de la classe ; le rang est la
   probabilité de ce sens. Classe et probabilité en désaccord : « partagé », en fin de liste.
6. `core/direction_classes.py` et `core/perf.TRADING_DAYS` sont les seules sources dans ces modules.

## Rejeté

- Newey-West seul : rejette trop sur les tranches du simulateur (8 % au lieu de 5 à h = 21).
- Juger P(hausse) contre sa médiane récente (QT3) : aucun effet.
- Changer le calibrateur par défaut (QT5) : la mesure est faite après coup, pas à l'entraînement.

## Conséquences

- Une cible sans champion calibré n'a plus de vue dans Black-Litterman.
- Les Sharpe déflatés affichés ne peuvent que se rapprocher de 50 %. Les intervalles de « Résultat réel » sont environ 2 à 3 fois plus larges.
- Les études de stratégies enregistrées gardent leurs chiffres ; les nouvelles portent la version 7.
- Les fonds ne changent pas.
