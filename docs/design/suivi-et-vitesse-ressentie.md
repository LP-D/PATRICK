# Suivi périodique commun, code des résultats à la demande, vitesse ressentie mesurée

Date : 2026-12-26. Code : `static/watch.js`, `static/page_kit.js`, `static/strategies_results.js`,
`static/placements_results.js`, `static/vitals.js`, `page_assets.py`, `templates/base_v2.html`, `i18n/browser.py`.
Tests : `tests/webapp/test_page_kit_js.py`, `tests/js/watch.test.js`, `page_kit.test.js`, `tracking.test.js`. Idées CO10, PE1, PE2, PE5, PE7, PE8, PE10, PR5, VI10.

## Contexte

- Chaque page suivait ses calculs avec sa propre minuterie. La barre d'actualisation appelait le serveur 30 fois par minute sans rien à suivre, et
  un suivi pouvait s'arrêter à la première erreur réseau sans le dire.
- Les petites fonctions `esc`, `fmt`, `pct`, `num`, `h` étaient recopiées dans une dizaine de scripts, avec des échappements plus ou moins stricts.
- `/strategies` et `/placements` chargeaient plus de 400 Ko de scripts, résultats compris, avant toute étude.
- La police à chasse fixe (40 Ko) était préchargée partout. Rien ne mesurait l'attente dans le navigateur.

## Décision

1. **Un seul suivi : `PatrickWatch.start`.** Un appel à la fois, arrêt quand l'onglet est caché, reprise au retour, trois nouveaux essais espacés
   après une erreur, puis un message qui dit que le suivi est interrompu. La barre d'actualisation appelle toutes les 2 s pendant un calcul, 15 s sinon.
2. **`PatrickKit` pour les fonctions vraiment identiques**, avec l'échappement le plus strict. Ce qui diffère par le sens reste dans sa page.
3. **Code des résultats à la demande.** Il se charge à la première étude, neuve ou rouverte ; un échec s'affiche et peut être retenté.
4. **Police préchargée seulement où elle sert à l'ouverture.** Ailleurs, une police de repli aux mêmes largeurs évite le saut de texte.
5. **Vitesse ressentie gardée sur ce PC** (`localStorage`) : 40 ouvertures par page, 4 versions, adresse réduite à sa rubrique. Rien n'est envoyé.
   Le tableau est dans Diagnostics.

## Écarté : préparer les pages au démarrage (PE7)

Mesuré sur la base de démonstration, deux démarrages : la première page ouverte prend 1,2 à 1,5 s, puis 40 à 100 ms ; les autres 0,02 à 0,9 s, puis
moins de 0,15 s. Le démarrage lui-même prend 18 à 19 s. Le gain se limite donc à environ une seconde, une fois par démarrage, et le
calcul se ferait au moment où l'on ouvre l'application : c'est ce que le délai de 20 s des tâches de fond évite. `cached_views.warm_async` prépare
déjà les vues lourdes après ce délai. Les pages les plus ouvertes ne sont connues que depuis cette version (point 5) : à revoir avec ces chiffres.

## Conséquences

- Un nouveau suivi passe par `PatrickWatch` ; un nouveau script qui utilise un de ces modules est servi avec lui sans rien déclarer (`page_assets.py`).
- Un calcul lancé depuis un autre onglet apparaît dans la barre au plus 15 s après, contre 2 s avant.
- Un onglet ouvert avant une mise à jour garde ses anciens scripts jusqu'à son rechargement.
