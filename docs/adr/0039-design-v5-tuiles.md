# ADR 0039 — Design v5 : espace de travail en tuiles

Date : 2026-12-13. Statut : acceptée. Demande de Léon (12/12) : un rendu professionnel et soigné, style Apple, avec les **formats** de deux
références (GridX : mosaïque de tuiles ; Trade Republic web : onglets d'espace, pilules, volet « Instrument »), sans en reprendre les
couleurs. L'audit des 49 pages est dans `docs/design/audit-v5-2026-12-12.md`. Remplace l'identité v4 « Terminal » (ADR 0019).

## Ce qui change

| Décision | Choix | Pourquoi |
|---|---|---|
| Panneaux | Tuiles en aplat, rayon 20 px, gouttière de 12 px, **aucune bordure** ; l'imbrication passe par un ton (`--surface-2`) | C'est le vide qui sépare. En v4, filets, cadres et en-têtes soulignés se superposaient |
| Mise en page | Mosaïque de 12 colonnes (`.mosaic`, `.span-N`) ; la taille d'une tuile suit l'importance de son contenu | La Synthèse alignait neuf chiffres de même poids sans graphique |
| Navigation | Catégories en **onglets** dans la barre du haut ; la barre latérale ne montre que l'espace ouvert ; pages d'usage en pied | L'arborescence complète prenait 40 rangs sur chaque page |
| Orange | Réservé à l'élément suivi, l'icône active et l'anneau de focus ; le bouton principal est blanc cassé (sombre) ou graphite (clair) | L'orange couvrait boutons, filtres, liens et barres : il ne désignait plus rien |
| Sélections | Gris plus clair (`--surface-3`), segments en pilule | Même raison |
| Verdicts | Un point de couleur et un texte, sans pastille encadrée | La couleur garde son sens, le tableau redevient lisible |
| Typographie | Inter partout, chiffres alignés ; mono réservée au code et aux identifiants ; **aucune capitale** | Phrases entières en mono et capitales espacées en v4 |
| Fiche d'un actif | Cours à gauche, volet de repères à droite (fourchettes du jour et de 52 semaines, rendements, écarts aux moyennes) | Format repris de Trade Republic ; les valeurs viennent de la série déjà chargée |
| Bandeau de cotations | Posé sur les pages de marché et de lancement seulement ; il défile en boucle de droite à gauche (demande de Léon du 13/12, la v5 l'avait d'abord figé) | Il défilait sur toutes les pages |
| Fin de run (`/ml`, `/dl`) | Cadre « Derniers résultats » toujours à l'écran : une conclusion (bat la référence ou non, en service ou non), puis AUC, Brier, hausse et baisse par horizon | Le rapport de 100 lignes × 34 colonnes s'effaçait dès que la file passait au run suivant |
| Aide « p-values » | Seulement sur les pages qui affichent un test | Elle couvrait le bas de chaque page |
| Pourcentages | Virgule décimale en français, y compris dans le panneau des mesures ; AUC, Brier et MCC gardent le point | « 51.0 % » et « 51,6 % » se côtoyaient |

## Ce qui ne change pas

- Noms de classes, identifiants, attributs et jetons lus par le JavaScript (contrat de `MASTER.md`).
- `chart_kit.js` reste le seul moteur de graphiques ; la palette catégorielle `--ra-c1…8` est inchangée.
- Règles de fond : aucun chiffre sans sa fiabilité, vert / rouge / jaune réservés au sens, les dix-huit règles de mouvement (ADR 0024).

## Défaut corrigé au passage

Sur les courbes datées, l'étiquette de fin et la variation lisaient l'avant-dernier point (`upperBound` dans `chart_kit.js`).

## Conséquences

- La densité baisse : corps 14 px (13), lignes de tableau 40 px (30). Un tableau long montre moins de lignes par écran.
- Les pages restent longues quand leur contenu l'est (`/ml`, dictionnaire) ; le dictionnaire et le vocabulaire ne dessinent que les sections
  visibles (`content-visibility`).
- 169 formats `'%.Nf'` hérités subsistent dans les gabarits (point décimal), plafonnés par `test_numfmt`.
