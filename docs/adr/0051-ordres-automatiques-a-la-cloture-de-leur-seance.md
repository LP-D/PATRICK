# ADR 0051 — Un ordre automatique s'exécute à la clôture de sa séance

Date : 2026-12-24. Statut : acceptée. Code : `fund/systematic.py` (`_settled_session`, `_read_after_close`, `_at_settled_session`,
`apply`), `fund/service.py` (`order_symbol`). Tests : `tests/fund/test_fund_auto_execution.py`.

## Constat (24/12/2026)

Dans les fonds reproductibles, 104 positions fermées affichaient un P&L de −2 € tout juste, soit les deux frais d'un euro. 103 avaient été
achetées et vendues le même jour au même prix. Dans les fonds quant, 414 positions avaient été ouvertes et fermées sur la même barre.

- Un signal du jour *t* demande une exécution à *t + 1 jour*. Le pilote passe un ordre dès que ce jour est atteint (`requested <= today`).
- Le cycle de la nuit tourne vers 4 h, avant la séance du jour. `service._execution_day` ne trouve pas encore la barre demandée. Il
  retombe alors sur la dernière barre connue, celle de la veille (tolérance `MAX_STALE_DAYS`, prévue pour une saisie à la main le matin).
- Conséquences :
  - **La vente d'une position tenue une séance partait au cours de l'achat.** Exemple : ELIS.PA, achetée le 22/12, vente due le 24/12
    écrite à 4 h 23 le 24/12, exécutée au cours du 22/12.
  - **L'achat partait au cours du jour du signal**, celui que le modèle venait de lire. 385 des 795 ouvertures automatiques des fonds
    reproductibles et 1 120 des 2 431 des fonds quant ont été exécutées à une clôture antérieure à leur jour demandé.
  - Le même biais vient de cotations stockées en retard : des cours lus le matin et jugés « frais » pendant 6 h.
- **Deuxième cause du même −2 €, indépendante de l'heure.** Un signal du vendredi est demandé le samedi. Samedi + 1 séance (`BDay`) donne
  lundi, le jour même où l'achat s'exécute. Un jour férié le jour demandé fait la même chose (signal du 24/12 : achat le 28/12 à Paris,
  échéance le 28/12).

## Décision

1. **Un ordre automatique attend la clôture de sa séance** (`_settled_session`). Il s'exécute à la première barre du titre à partir du
   jour demandé, et jamais après `today`.
   - Si cette barre manque : l'ordre reste « en attente », et le cycle suivant le passe au bon cours.
   - Si c'est la dernière barre stockée : elle ne compte que si les cours ont été lus après la fin de la séance. Le test est
     `session_calendar.bar_is_final`, jugé à l'heure du relevé (`refreshed_at`) et non à l'heure du cycle.
2. **Une fermeture ne s'exécute jamais sur la séance de l'ouverture.** Une fermeture à l'horizon s'exécute au plus tôt N séances après
   l'exécution de l'ouverture, ou après le jour demandé si celui-ci est plus tard (renouvellement).
3. **Une paire couverte part entière ou pas du tout.** La couverture s'exécute à la séance de l'actif ou après.
4. **Une série figée depuis plus de `MAX_STALE_DAYS` n'attend pas indéfiniment** : l'ordre part à `place_order`, qui le refuse avec son
   motif, comme avant.
5. **Les saisies à la main ne changent pas.** Un ordre du matin part au dernier cours connu, et l'aperçu de la page le dit.

Rejeté :
- Corriger la date d'échéance dans `decide_directional` (`due`). Les notes des fermetures changeraient, des ouvertures passées deviendraient
  des renouvellements, et des positions ouvertes sortiraient du plan sans jamais se fermer.
- Rendre `_execution_day` strict pour tout le monde : cela casserait la saisie du matin.

## Conséquences

- Les ordres du jour s'écrivent un cycle plus tard (le cycle d'après la clôture, ou celui de la nuit suivante), toujours au cours de
  clôture de leur séance. Le compte rendu du cycle les compte en « en attente ».
- Une position à 1 séance achetée sur un signal du vendredi est vendue le mardi.
- **L'historique n'est pas réécrit par ce changement.** Les ordres déjà passés au mauvais cours restent tels quels. Leur correction est
  une opération à part, à valider par Léon (aperçu sur une copie de la base d'abord).

## Recalage de l'historique (24/12/2026, validé par Léon pour les fonds reproductibles et quant)

`patrick fund resettle [--category real|quant] [--strategy str_...] [--apply]` (`patrick/fund/resettle.py`) ramène chaque ordre
automatique déjà passé sur la séance où le cycle corrigé l'aurait exécuté, avec la même règle (`systematic._settled_session`, sur les
cotations stockées, sans réseau) :

- jour demandé : celui du plan de la règle ; règle sans plan (retirée, run élagué) : lendemain du signal pour une ouverture, échéance
  recalculée depuis l'ouverture corrigée pour une fermeture orpheline, et pour une autre fermeture à l'horizon, échéance ou signal
  contraire, devinés depuis les notes. Mesuré sur les fermetures dont le plan se calcule encore, ce choix tombe juste 93 % du temps
  (reproductibles) et 96 % (quant) ;
- prix : clôture de la séance retenue, en titres d'alors (l'historique stocké est ajusté des fractionnements postérieurs), change du même
  jour. Quantité et frais inchangés ;
- séance pas encore close : l'ordre est retiré avec la fermeture de sa position, le cycle suivant le repasse ;
- ouverture qu'il n'y a plus de quoi payer une fois les autres recalées : retirée avec sa fermeture (le cycle l'aurait refusée).

Aperçu par défaut. `--apply` : seulement sur le PC qui pilote les fonds (ADR 0048), sous le verrou du cycle, après une sauvegarde JSON de
chaque fonds modifié (`backups/fonds_recalage_<stratégie>_<date>.json`), en une transaction par fonds. À lancer une fois PATRICK mis à
jour et relancé : l'ancien cycle repasserait au mauvais cours les ordres retirés.

Aperçu du 24/12/2026 sur la base de ce PC : fonds reproductibles, 671 ordres recalés, 68 retirés, P&L total -336,04 € -> -4,43 €, 109
positions à la même séance -> 0 ; fonds quant, 1 888 recalés, 239 retirés, -562 800 € -> -259 889 €, 414 -> 0. Aucune violation créée.
Plusieurs fonds baissent : c'est une correction, pas une amélioration.
