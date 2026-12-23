# Audit de l'interface et direction v5

2026-12-12, sur `origin/main` (bea4239). 49 pages ouvertes à 1440 px en sombre, 8 en clair, 14 à 390 px. Mesures faites sur le rendu de 40 pages (`#main`) et sur la coque commune.
Données synthétiques (`scripts/make_demo_db.py`) : les pages vides (Registre, Patrimoine, Risque, News, Carnet) ne sont pas jugées sur leur vide.

## Verdict

La liste de contrôle d'unslop trouve peu de défauts classiques : aucun emoji, aucun dégradé de teinte, aucune lueur, aucun texte en dégradé, un seul jeu d'icônes.
L'écart avec un rendu de type Apple vient d'ailleurs : tout a la même importance, l'orange et le gras sont partout, les rythmes ne tombent pas sur une grille, et la coque parle plus fort que les données.

## Défauts qui gênent l'usage (à corriger quelle que soit la direction)

1. `/strategies` : le bouton « Lancer l'étude » est recouvert en permanence par la barre « Comprendre les p-values » (bouton à y = 860-881, barre à partir de 863).
2. `/runs` à 390 px : le champ Recherche occupe 220 px de haut (`flex: 1 1 220px` appliqué en colonne).
3. `/strategies` à 390 px : la page déborde (529 px de large), à cause du sélecteur de fichier natif.
4. `/connaissances` et `/exploration` : champs de recherche sans style (gris `#3B3B3B`, angles droits ; 21 px de haut dans Exploration).
5. Barre latérale : le bas des lettres g, p, ç est coupé (`line-height` de 13 px avec `overflow: hidden`).
6. Barre latérale : sur `/risque`, l'entrée active est à moitié sous le pied (elle finit à 831, la zone visible à 815).
7. Tous les textes : `tnum` (chiffres de largeur fixe) est posé sur `body`, ce qui élargit aussi les traits d'union : « Achat - conservation », « p - values », « au - dessus ».
8. `/connaissances/dictionnaire` : 121 119 px de haut, 12 365 éléments affichés d'un coup.
9. `/targets/X`, table des signaux : la date ISO se coupe en deux lignes (« 2026-11- / 26 »).

## Espacement

10. 79 % des marges et paddings rendus sont hors de la grille de 4 px (5, 6, 7, 10, 14 px) ; 46 % des écarts (`gap`).
11. Rangs de navigation de 26 px, écart de 1 px : sous la densité d'une liste latérale macOS (28 à 32).
12. Boîtes dans des boîtes : 1 443 éléments entièrement bordés sur 39 pages, jusqu'à 3 niveaux (panneau, table encadrée, pastille).
13. `/fonds` : 80 px de vide réservés sous le régime de marché ; `/reel`, `/news`, `/predictions` : KPI collés au texte qui les précède.

## Couleur

14. Noir pur et panneaux presque noirs : les surfaces ne se distinguent que par leurs filets.
15. Orange sur l'élément actif, les liens, les boutons, les pastilles, la loupe, les cases, les barres et les périodes : il ne signale plus rien.
16. `/runs` : trois rangées de pastilles, trois pastilles orange pleines ; la première ligne de données arrive à 561 px sur 900.
17. Vert, rouge et jaune sur de simples comptes : « Modèles terminés 27 » en vert, « Historique court 11 » en jaune, « 0 » en vert dans le Registre.
18. `/connaissances` : trois grands blocs bruns (saumon en clair).
19. Carte « Où est le signal » : fond orangé et cadre vert épais sur les mêmes cases.
20. `/portfolio` : « baissiers » en jaune, alors que la règle du 12/12 impose le rouge.

## Icônes et coque

21. Quatre chemins vers les mêmes pages : barre latérale, menu « Parcourir », Ctrl K, fil d'Ariane.
22. Six icônes sans libellé, plus l'étoile, dans la barre du haut.
23. Titre « Navigation » au-dessus de la navigation, filets entre les groupes et guides verticaux en plus des retraits.
24. Bandeau de cotations qui défile sans fin sur toutes les pages (seule animation sans objet).
25. Barre « Comprendre les p-values / Procédure appliquée au run affiché » sur toutes les pages, y compris Réglages et Patrimoine, où aucun run n'est affiché.

## Textes

26. Synthèse : le même fait (3 runs suspects) est dit trois fois, dans À faire, dans un KPI et dans un bandeau rouge.
27. Dates ISO (« 2026-11-26 ») dans une interface française, à côté de « 11 déc. 2026 ».
28. Restes techniques ou anglais : « daily », « Equity », « jamais mis en cache », « courante (20 barres) », « symbol_a:symbol_b:sens ».
29. Nom différent entre le menu et la page : Comptes / Patrimoine, Parcours / Connaissances du quant, Ticket d'ordres / Ticket d'ordre, Stratégies / Laboratoire de stratégies.
30. Jusqu'à 17 « ? » sur une page (`/resultats`), posés sous la ligne de base des titres.

## Typographie

31. Six graisses (400, 500, 550, 600, 650, 700) ; 41 % des textes sont à 500 ou plus, donc rien ne ressort.
32. Jusqu'à 8 tailles sur une page ; titre de page à 22 px, à peine plus grand que les titres de section.
33. JetBrains Mono sur des phrases entières (lots de `/ml`, régime de `/fonds`, loupe) et non sur les seuls chiffres.
34. Espacement des lettres négatif sur des textes de moins de 16 px.
35. Capitales espacées dans la barre latérale et les en-têtes de tableau (choix confirmé le 12/12, remis en question par la direction ci-dessous).
36. Virgule et point décimaux sur le même écran : « 51.0 % » et « 51,6 % », « +14.21% » et « +4,43 % ». Le point des AUC et Brier est volontaire ; celui des pourcentages ne l'est pas.

## Mise en page

37. Synthèse : neuf KPI de même poids, une case vide, aucun graphique. Aucun élément ne répond d'un coup d'œil à « est-ce que les modèles marchent ? ».
38. `/ml` : 23 cartes de lots identiques avant la barre de lancement, qui n'arrive qu'à 1 635 px ; page de 3 192 px.
39. `/macro` : chaque vignette porte sept périodes, sept outils et une aire colorée ; la barre d'outils recouvre la courbe.
40. Deux boutons principaux sur `/fonds`, `/targets/X` et `/reglages`.

## Détails

41. Rayons de 4, 6, 8 et 10 px, plus des pilules : pas de logique d'emboîtement.
42. Hauteurs de contrôle de 16 à 40 px, jusqu'à 7 sur une même page (`/ml`, `/exploration`).
43. « Filtrer les lignes » et « CSV » sur des tableaux de 8 lignes.

## Direction

- **Produit.** PATRICK entraîne des modèles sur 509 cibles de marché et dit lesquels tiennent encore après correction statistique et frais ; pour un chercheur qui lance le soir et relit le lendemain.
- **Caractère.** Calme, exact, sans complaisance.
- **Monde.** L'instrument de mesure : graphite, acier, verre gradué, et une seule aiguille orange.
- **Moments.** Synthèse : la courbe « Bonne direction en réel » avec son intervalle, face à « toujours hausse » et au hasard. Fiche d'un actif : le cours et son cône de prévision, seuls en grand.
- **Signature.** Le repère du hasard : un trait gradué, une marque à 0,500, un point orange seulement quand le score dépasse le hasard, gris sinon. Il traduit la règle du produit : aucun chiffre sans sa fiabilité.

### Ce que la direction change

| Sujet | v4 | v5 |
|---|---|---|
| Surfaces sombres | `#000` / `#111113` | `#161617` / `#1D1D1F`, barre latérale `#111112` |
| Surfaces claires | `#F2F2F7` / blanc | `#F5F5F7` / blanc |
| Orange | partout | icône active, série suivie, repère du hasard, anneau de focus |
| Bouton principal | orange plein | blanc cassé (sombre) ou graphite (clair) |
| Filtres | pastilles pleines | contrôle segmenté gris |
| Chiffres | JetBrains Mono | Inter à chiffres alignés ; mono réservée aux identifiants et au code |
| Graisses | 6 | 400 et 500, 600 pour les titres |
| Titre de page | 22 px | 30 px |
| Rayons | 4 / 6 / 8 / 10 | 5 / 8 / 10 / 16, emboîtés |
| Capitales | tableaux et menus | aucune |
| Navigation | tout déplié, 26 px | rangs de 32 px, seule la rubrique courante dépliée |
| Barre du haut | menu, étoile, 6 icônes | fil, recherche, notifications, thème ; le reste en pied de barre latérale |
| Bandeau de cotations | défile partout | immobile, sur Synthèse et les pages de marché |
| Barre p-values | fixe partout | seulement sur les pages qui montrent un test |

### Contraintes

- Classes, identifiants et noms de jetons conservés (contrat de `MASTER.md`), valeurs en `#rrggbb` ou `rgba()` pour `chart_kit.js`.
- « PATRICK » reste. SF Pro n'est pas redistribuable : Inter est gardée.
- Tests à amender avec la direction : `test_ui_lot_a` (`--radius: 6px`, `--radius-card: 10px`, pastille active pleine), `test_machine_card_and_ticker` (hauteur du bandeau), `test_ui_shell` (barre du haut).
- `MASTER.md` passe en v5, avec une ADR.

## Combinaison retenue (12/12)

Léon a validé toutes les propositions et demandé d'y combiner les formats de GridX et de Trade Republic web. Décision : `docs/adr/0039-design-v5-tuiles.md` ; règles à jour : `../MASTER.md`.

| Pris à | Format | Où |
|---|---|---|
| GridX | Mosaïque de tuiles de tailles inégales, grands rayons, pas de bordure | Synthèse, fiche d'un actif |
| GridX | Tuile dans la tuile, un ton plus clair | chiffres, lots, formulaires |
| Trade Republic | Onglets d'espace en haut à gauche | barre du haut |
| Trade Republic | Carte des marchés en pavés | Synthèse (signaux du jour), Indices |
| Trade Republic | Volet « Instrument » : fourchettes avec curseur, libellé gris et valeur | fiche d'un actif |
| Trade Republic | Filtres en pilules et tableaux sans filets | toutes les pages |

Écarts avec la direction ci-dessus : fond `#0F0F10` et tuiles `#19191B` (au lieu de `#161617` / `#1D1D1F`), pour que l'écart de ton remplace la bordure ; rayon de tuile 20 px (au lieu de 16) ; lignes de tableau 40 px.
