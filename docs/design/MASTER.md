# Design System Master File — v5 « Tuiles »

> Une seule source pour toute l'interface : ce fichier. Aucune page n'a de règles à part.

---

**Project:** PATRICK
**v5 (tuiles) :** 2026-12-13 — rendu Apple et formats de GridX et Trade Republic (demande de Léon). Décision : `docs/adr/0039-design-v5-tuiles.md` ; audit : `audit-v5-2026-12-12.md`.
**v4 « Terminal » (remplacée) :** 2026-11-09 — « très pro, style Bloomberg, avec la propreté d'Apple » (demande de Léon). Remplace v3 « Cockpit Pro » (2026-09-25 : bleu de marque, cartes à 20 px avec ombre douce, boutons en pilule à dégradé). Décision et mesures : `docs/adr/0019-design-v4-terminal.md`. Historique v3 : `git log --follow -- docs/design/MASTER.md`.
**Category:** Financial Dashboard — outil interne de recherche quantitative, pas un produit commercial.

**Fichiers :** `webapp/static/patrick.css` (feuille principale), `analysis.css` (pages d'analyse), `knowledge.css` (Connaissances), `webapp/templates/base_v2.html` (shell), `webapp/static/shell.js` (thème, rail, tiroir, palette), `webapp/icons.py` (icônes).

**Contrat de migration (inchangé depuis la v3) :** tous les noms de classes, identifiants et attributs utilisés par les gabarits, le JS et les tests sont conservés ; les jetons lus par le JS (`--brand`, `--brand-soft`, `--mono`, `--text`, `--text-3`, `--bg`, `--chart-bg`, `--chart-grid`, `--line-strong`, `--pos`, `--neg`, `--warn`, `--neutral-soft`, `--ra-c1…8` et les alias hérités) gardent leur nom et une valeur `#rrggbb` / `rgba()`. La v5 garde ce contrat ; seuls la coque, la Synthèse et la fiche d'un actif changent de balisage.

---

## Principes

1. **Des tuiles, pas des cadres.** Tout contenu est dans une tuile en aplat (`--surface`, rayon 20 px, marge 20 px) séparée par une gouttière de 12 px. Aucune bordure ni filet décoratif. Dans une tuile, un bloc imbriqué prend `--surface-2`, un état choisi `--surface-3`.
2. **La taille suit l'importance.** Une mosaïque de 12 colonnes : une grande tuile répond à la question de la page, les autres la complètent. Un seul chiffre héros (`--fs-hero`) par page.
3. **Aucun chiffre sans sa fiabilité** (hérité de la Phase 7) : `metric(label, value, reliability)` impose le troisième argument.
4. **L'orange désigne, il n'habille pas.** `--brand` marque la série suivie, l'icône de la page active et l'anneau de focus. L'action principale prend `--action` (blanc cassé ou graphite), une sélection `--surface-3`. Vert / rouge / jaune réservés au **sens** (gain / perte / alerte), bleu `--info` à « en cours » ; jamais décoratifs.
5. **Un verdict = un point et un mot.** Pas de pastille encadrée autour d'un état dans un tableau.
6. **Deux thèmes de première classe.** Graphite par défaut, clair sur le gris de macOS. Choix persisté (`localStorage['patrick-theme']`), sinon préférence OS, appliqué avant le premier rendu.
7. **Une échelle, pas des valeurs.** Tailles, rayons, hauteurs de contrôle et durées viennent des jetons ; une valeur en dur dans une règle de page est un défaut.

## Jetons

Définis sur `:root` (sombre) et `:root[data-theme="light"]` (+ `@media (prefers-color-scheme: light)` pour `:root:not([data-theme])`). Contrastes WCAG calculés (luminance relative), sur `--bg` / `--surface`.

| Rôle | Sombre | Clair | Usage |
|---|---|---|---|
| `--bg` | `#0F0F10` | `#F5F5F7` | fond de page, barre latérale, barre du haut |
| `--surface` | `#19191B` | `#FFFFFF` | tuile |
| `--surface-2` | `#212124` | `#F5F5F7` | tuile imbriquée, champ, survol |
| `--surface-3` | `#2A2A2D` | `#EDEDF0` | état choisi, bouton secondaire, piste |
| `--line` / `--line-strong` | blanc 8 % / 16 % | noir 10 % / 20 % | couches flottantes, lignes d'une liste longue ; jamais le tour d'une tuile |
| `--text` | `#F5F5F7` (16,1 sur `--surface`) | `#1D1D1F` (16,8) | texte |
| `--text-2` | `#AEAEB2` (7,9) | `#48484A` (9,1) | texte secondaire, libellés |
| `--text-3` | `#96969B` (6,0) | `#636368` (6,0) | métadonnées |
| `--action` / `--on-action` | `#F5F5F7` / `#161617` | `#1D1D1F` / `#FFFFFF` | bouton principal |
| `--brand` | `#FF9F0A` (8,5) | `#B84600` (5,4) | série suivie, icône active, focus ; texte posé dessus `--on-brand` (noir / blanc) |
| `--pos` | `#30D158` | `#146C2E` | gain, significatif, OK |
| `--neg` | `#FF5A50` | `#C80014` | perte, erreur, drawdown |
| `--warn` | `#FFD60A` | `#7F5300` | à vérifier, biais signalé (jaune : distinct de l'orange d'identité) ; **jamais une baisse** : une baisse prédite ou constatée est rouge (`--neg`) |
| `--info` | `#409CFF` | `#005BBF` | « en cours », bannière d'information |
| `--chart-bg` / `--chart-grid` | `#19191B` / blanc 7 % | `#FFFFFF` / noir 8 % | fonds et grilles de graphiques : le graphique fait partie de sa tuile |
| `--ra-c1…8` | bleu `#3987E5` … rouge `#E66767` | bleu `#2A78D6` … rouge `#E34948` | séries catégorielles des graphiques (voir *Graphiques*) |

Variantes `*-soft` (fonds teintés de badges et bannières). **Alias hérités** (`--color-*`, `--accent-ink`, `--ok-ink`, `--error-ink`, `--ink-2`, `--ink-text-2`) pointent vers ces jetons.

**Échelles fixes** (communes aux deux thèmes) :

| Famille | Jetons |
|---|---|
| Texte | `--fs-xs` 12 · `--fs-sm` 13 · `--fs-base` 14 · `--fs-md` 17 · `--fs-lg` 20 · `--fs-xl` 22 · `--fs-2xl` 28 · `--fs-title` 30 · `--fs-hero` 44 (px) |
| Rayons | `--radius-sm` 6 (étiquettes) · `--radius` 10 (champs, rangs de navigation) · `--radius-lg` 12 (tuiles imbriquées) · `--radius-card` 20 (tuiles, fenêtres) · `--radius-pill` (boutons, segments, filtres) |
| Hauteurs | `--control-h` 36 · `--row-h` 40 · `--topbar-h` 60 · 44 en pointeur grossier |
| Espacements | `--space-2xs` 2 · `xs` 4 · `sm` 8 · `12` · `md` 16 · `lg` 24 · `xl` 32 · `2xl` 48 ; `--gutter` 12 entre deux tuiles, `--tile-pad` 20 dans une tuile |
| Mouvement | `--ease-out` ; 120 ms pour les états, 140–220 ms pour une couche qui s'ouvre ; tout est coupé par `prefers-reduced-motion` |

## Typographie

- **UI et chiffres :** Inter (variable, vendorisée, OFL), **14 px** de base, chiffres alignés (`tabular-nums`). Graisses 400 et 500, 600 pour les titres.
- **Code et identifiants seulement :** JetBrains Mono (variable, vendorisée, OFL).
- Titre de page 30/600 ; titre de tuile 17/600 ; sous-titre de tuile (`h3`) 14/600 ; libellé de chiffre 13 `--text-2` ; chiffre clé 28/500, héros 44 ; en-tête de tableau 12 `--text-3`.
- **Plancher de 11 px** (`--fs-xs`) pour tout texte, repères et axes compris.
- **Aucune capitale** de style : casse de phrase partout, en-têtes de tableau et navigation compris. Seuls les codes le restent (VIX, AUC, FUT).
- **Écart sous le titre de page** : 4 px avant un sous-titre visible, sinon `--space-md` (16 px) avant le premier bloc, y compris quand `help.js` replie le sous-titre derrière le « ? ».
- Lecture longue (cours de Connaissances) : 15 px, ligne ≤ 80 caractères.
- Aucune requête externe (pas de CDN de polices).

## Shell

- **Barre latérale** 240 px (`--sidebar-width` ; rail replié) sans fond propre, rangs de 32 px : marque, rubriques de **l'espace ouvert** (la catégorie de la page ; seule la rubrique courante est dépliée), puis en bas les pages d'usage (Vocabulaire, Réglages, Santé, Diagnostics) et le pied (langue + repli). < 1024 px : tiroir avec l'arborescence complète, **hors de l'ordre de tabulation quand il est fermé** (`visibility: hidden`).
- **Barre du haut** collante, opaque : **onglets d'espace** (une catégorie = un onglet), menu en blocs (« Parcourir »), épingle, recherche en pilule (palette, Ctrl K / ⌘K / `/`), cloche, thème. Le fil de localisation est au-dessus du titre, seulement sur une page enfant (un run, un actif). ≤ 640 px (WCAG 1.4.10, 320 px sans défilement) : Vocabulaire, Réglages, Santé, Diagnostics, la cloche et le thème passent dans le menu « Plus d'actions » (`.topbar-more-btn` « … » → `.topbar-more`, libellé visible de chaque ligne = son `aria-label`) ; épingle, loupe et puce machine restent dans la barre, le fil ne garde que la page courante. Au-delà, `.topbar-more` est en `display: contents` : barre et ordre de tabulation inchangés. Barre pleine (1024-1200 px, puce machine allongée) : le fil passe en dernier — les libellés de la loupe et de la puce se replient d'abord (une ligne, jamais sous leur premier mot ; libellé de la loupe masqué sous 1080 px rail ouvert), puis la catégorie et les parents du fil (jusqu'à « C… »), la page courante en dernier ; jamais de texte sous les boutons.
- **Bandeau des variations** au-dessus, seulement sur les pages de marché et de lancement : variations colorées par le sens. Il défile en boucle de droite à gauche, comme un panneau de Bourse (45 px/s, seule animation continue de l'interface) ; arrêté sous la souris et au clavier, immobile et défilable à la main en mouvement réduit.
- **Menu en blocs** : une colonne par catégorie, la courante en aplat `--surface-2` ; comportement inchangé (clic, clavier, Échap, survol différé à la souris).
- **Palette de commandes** : entrées = registre de navigation, recherche insensible aux accents.
- **Contenu** : colonne `max-width: 1680px`, marges 20 × 24 px (16 px mobile). Lien d'évitement « Aller au contenu » visible au focus.

## Composants (classes stables)

| Composant | Classes | Notes |
|---|---|---|
| KPI | `.metric-grid > .metric` (`.metric-label`, `.metric-value.status-*`, `.metric-reliability`) | une tuile par chiffre, gouttière de 12 px ; aucune animation. 5 cases : une rangée au-delà de 1 280 px ; 7–8 cases : 4 colonnes au plus. Un état se lit au point posé devant le libellé, jamais à un chiffre coloré. Même dessin pour `.headline-metrics` |
| Mosaïque | `.mosaic > .span-N` (`.stack`, `.tile-in`) | 12 colonnes ; `.stack` empile deux tuiles dans une colonne, `.tile-in` est une tuile imbriquée |
| Volet de repères | `#instrument.instrument` (`.range-row`, `.returns-grid`, `.facts-tight`) | fiche d'un actif : fourchettes avec curseur, rendements, liste libellé / valeur (`asset_stats.js`) |
| Panneau | `.card` (`h2`, `.card-head`), `.dash-panel` (`.dash-panel-title`) | aplat `--surface`, rayon `--radius-card`, aucune bordure ; le titre ouvre la tuile sans filet ; seule une tuile cliquable réagit au survol (ton) |
| Tableau | `.table-scroll > .data-table` (`th.num`/`td.num`, `tr.best`) | lignes `--row-h` sans filet, en-têtes 12 px gris (la colonne triée en encre), chiffres à droite, en-tête collant ; tri ▲ ▼. Une largeur de colonne se pose par **classe** (`.hc-*` de l'Historique), jamais par rang (`nth-child`) : ajouter une colonne décalait toutes les autres. Place réduite : les colonnes secondaires se retirent (`@container runs`), les en-têtes passent sur deux lignes |
| Badge | `.status-badge.status-{ok,error,warning,pending,neutral,disabled}` | point de couleur + texte, sans fond ; `pending` = bleu `--info`. L'état d'un run s'écrit avec le filtre `run_status` (« terminé », « en file »…), jamais la valeur brute de la base |
| Type, classe, algorithme | `.kind-badge`, `.ac-badge`, `.algo-tag` | une catégorie n'est ni bonne ni mauvaise : fond neutre, aucune couleur de sens ; le type porte un point `--ra-c*` ; une cible synthétique (`X__val`, `X__alpha_Y`) prend la classe de son actif |
| Bannière | `.banner.banner-{error,warning,info}` | aplat teinté selon l'état (`*-soft`), rayon `--radius-lg`, sans filet |
| Boutons | `button.primary` / `.btn` (`--action`, texte `--on-action`) et `.btn-secondary` (`--surface-3`, sans bordure) ; `.btn-ghost`, `.icon-btn`, `.btn-danger` (rouge sur fond teinté) | `--control-h`, pilule, 44 px en pointeur grossier. Un seul bouton principal par page ; `.btn-arrow` sur l'action principale. L'attribut `hidden` doit masquer : un composant qui pose son propre `display` rejoint la règle `:is(button, .btn, …)[hidden]` |
| Champs | `.run-form`, `.form`, `.filter-bar`, `:where(.card, .filter-bar, .dash-panel)` | `--control-h`, fond `--surface-2`, sans bordure ; focus = anneau orange de 2 px |
| Focus clavier | `:focus-visible` | anneau `--focus` de **3 px**, décalé de 2 px (−3 px à l'intérieur des lignes et onglets), partout |
| Info-bulles | `.info-icon`, `.help-q`, `.tip[data-tip]`, `.help-pop`, `.glossary-popover` | couches flottantes : rayon `--radius-lg`, ombre `--shadow-lg`. Un seul « ? » par titre de page : les définitions du glossaire suivent l'aide dans la même bulle (`PatrickGlossary.definitions`) |
| Pastilles de filtre | `.kind-tabs > .kind-tab` (+ `.kind-count`), `.vocab-chip`, `.kb-chip` | segments gris dans une pilule, l'actif en `--surface-3` |
| Filtres d'une liste | `.history-bar`, `.history-filter-panel`, `.filter-chips` | une ligne (recherche, ordre, « Filtres ») ; le reste dans un panneau fermé, une puce à retirer par filtre actif ([pages épurées](pages-epurees.md)) |
| Avancement d'un lot | `.batch-done > progress.batch-bar` + « fait / total » | gris, jamais vert : un avancement n'est pas un verdict |
| Barre de P(hausse) | `.pred-pup > .pred-bar` | pleine et en % si calibrée ; `.is-raw` hachurée et « score » sinon ; la couleur reste sur le verdict |
| Segments | `.segmented` / `.preview-range-buttons > .range-btn`, `.ra-seg` | même dessin que les filtres ; `.link-seg` pour une suite de liens (horizons, fenêtres) |
| Onglets | `.exp-tabs [role=tab]`, `.run-tabs a` | soulignés (trait de 2 px à l'encre du texte), même dessin |
| Index de sections | `.section-index > a[href="#…"]` | barre collée opaque, liens texte ; la section en cours passe à l'encre |
| Barre de lancement | `.launch-bar` (`[data-confirm]`) | collée au bas du panneau, aplat ; confirmation en jaune `--warn` |
| Retour en haut | `#to-top.to-top` | carré arrondi `--radius-card`, au-dessus du bandeau d'aide |
| Patrimoine | `.account-grid > .account-card[data-kind]`, `.drop-zone[data-over]`, `.draggable-row`, `.drop-target` | comptes en aplat, valeur mono |

## Graphiques

**Un seul moteur : `webapp/static/chart_kit.js` (`PatrickPlot.create(hôte, options)`)**, canvas sans bibliothèque. Aucune page ne dessine plus sa propre toile : aperçu de cible, statistiques par actif, dérive des phases, fonds, patrimoine, Exploration et RL (via `PatrickCharts.lineChart/barChart` de `charts.js`, enveloppes minces au même contrat qu'avant) passent tous par lui.

- **Interactions** (souris, clavier, tactile) : glisser = sélection puis zoom ; Maj + glisser, un doigt (tactile) ou ← → = déplacer la fenêtre zoomée ; Ctrl/⌘ + molette ou pincement = zoom centré sur le curseur (la molette seule défile la page) ; double-clic, Échap, Origine ou « Tout » = vue initiale ; boutons zoom +/− / réinitialiser au survol (toujours visibles au tactile et quand un zoom est actif) ; périodes 1M…Tout sur les séries temporelles.
- **Échelles** : l'axe Y est recalculé sur les points *visibles* à chaque zoom (graduations « rondes », décimales cohérentes, marge calculée sur la largeur réelle des étiquettes) ; les repères (`hlines`, `band`) ne comptent qu'à la vue initiale ou s'ils sont proches des données ; l'axe du temps choisit jours / semaines / mois / années selon la fenêtre.
- **Lisibilité** : infobulle (date + valeur de chaque série, en nœuds texte), légende cliquable (masquer une série recalcule l'échelle), trous honnêtes (une valeur absente coupe le trait), décimation min/max par colonne de pixels au-delà de 2 points par pixel.
- **Rendu « cotation »** (Yahoo Finance / Boursorama / Bloomberg), défaut des courbes (`finance: false` pour l'éteindre) : axe des valeurs à **droite**, grille horizontale en pointillés, **aire dégradée** sous une courbe seule, **étiquette du dernier point** sur l'axe (pastille de la couleur de la courbe, fil pointillé), **réticule** à pastilles (valeur sur l'axe, date en bas). Options : `trend: true` (vert / rouge selon la variation de la fenêtre + niveau de départ en pointillés), `quote: true` (en-tête : dernière valeur, variation absolue et en %, date ; suit le survol), `ohlc: {open, high, low}` (bascule **Courbe / Bougies**, infobulle O H L C), `volume: [...]` (barres sous la courbe, colorées selon le sens), `initialDays: N` (vue de départ sur les N derniers jours), `quoteTitle: false`. Périodes : 1M 3M 6M **YTD** 1A 5A Tout. Les couleurs restent des jetons (`--pos` / `--neg` ne servent qu'au sens du mouvement). Source des bougies : `market_data.price_history` (yfinance ; FRED n'a que des clôtures), transmises par `/api/preview/{symbol}` et `/api/asset-stats/{symbol}`.
- **Contrat de toile** inchangé : couleurs lues dans les jetons au tracé, redessin sur `patrick:themechange` et au redimensionnement (`ResizeObserver`), buffer = boîte CSS × `devicePixelRatio`, `aria-label` régénéré avec les vraies bornes de la fenêtre visible, libellés via `window.I18N` (clés `chart_*`).
- **Couleurs des séries** : une série seule prend `--brand` ; plusieurs séries prennent les **séries catégorielles `--ra-c1…8`** dans cet ordre fixe (bleu, orange, vert d'eau, jaune, magenta, vert, violet, rouge), définies dans `patrick.css` pour les deux thèmes et validées par `validate_palette.js` (skill dataviz) : bande de luminosité, chroma, écart daltonien adjacent ≥ 8,4, vision normale ≥ 17,4, contraste ≥ 3:1 sur `--chart-bg`. Une 9ᵉ série se replie dans « Autres » ; une couleur suit l'entité, jamais son rang. `--pos` / `--neg` / `--warn` ne servent jamais d'identité de série (dérive des phases, comparaison RL et référence du patrimoine corrigées en v4).
- **Nouveau graphique** : créer un hôte `<div>` (jamais une `<canvas>`) et appeler `PatrickPlot.create`. Fonctions pures testées sous Node : `tests/js/chart_kit.test.js` (lancé par `tests/webapp/test_chart_kit_js.py`).

---

### Navigation Registry (extension formelle, post-lock)

> **Introduit par :** commit `6b5a0bd` (branche `feature/nav-categories-registry`). Étend le pattern *Internal Cockpit* ci-dessus : la « fixed left sidebar navigation » n'est plus une liste de liens écrite à la main, c'est le rendu d'un registre unique.

**Source unique :** `patrick/patrick/webapp/nav_registry.py`. `templates/base_v2.html` itère `nav_sections(request.url.path)` (global Jinja enregistré dans `webapp/app.py`) et ne contient **aucun** `<a href>` de nav en dur — garanti par `tests/webapp/test_nav_registry.py::test_base_template_has_no_hardcoded_nav_link`.

**Structure :**

| Objet | Champs | Rôle |
|-------|--------|------|
| `NavCategory` | `key`, `label` (repli FR), `label_key` (i18n) | Section de la sidebar. Tuple `CATEGORIES`, ordre fixe = ordre d'affichage. |
| `NavEntry` | `slug` (unique), `label` (repli FR), `url`, `category`, `order`, `label_key` (i18n, optionnel), `child_routes` | Un lien de nav. `child_routes` = pages paramétrées rattachées à l'entrée mais non listées (ex. `/runs/{run_id}/detail`, `/targets/{ticker}`). |
| `NON_PAGE_PREFIXES` / `NON_PAGE_ROUTES` | — | Routes GET qui ne sont pas des pages (`/api/*`, `/static`, `/set-lang/*`, statut/résultats/téléchargements de run). |

**Onglets entre pages sœurs (ADR 0052) :** quand plusieurs pages parlent d'un même sujet, une seule a une entrée de menu ; les autres sont listées dans
`PAGE_TABS` et rendues en onglets au-dessus du titre (`.run-tabs.page-tabs`). Ne pas ajouter une entrée de menu pour une page de même sujet.

**Zoom des graphiques (ADR 0052) :** tout graphique se zoome, avec les mêmes gestes et boutons (`chart_kit.js`, `svg_zoom.js`). Interdit de couper le zoom ;
un nouveau SVG `role="img"` rendu par le serveur s'ajoute à `CHARTS` dans `svg_zoom.js`.

**Taxonomie — 6 catégories fixes, dans cet ordre :**

| Clé | En-tête | Règle d'appartenance |
|-----|---------|----------------------|
| `pilotage` | PILOTAGE | Piloter la station : vue d'ensemble, suivi des runs, prédictions, analyses transverses, santé des données. |
| `modeles` | MODÈLES | Cadrer et lancer un entraînement, une page par famille : machine learning, deep learning, reinforcement learning. |
| `classes_actifs` | CLASSES D'ACTIFS | Ce que PATRICK modélise, présenté par famille de sous-jacents (univers, matières premières, macro, actions…), y compris les vues cross-actifs sur l'univers PATRICK (`/portfolio` : agrégation de signaux par classe + allocation HRP). |
| `simulation` | SIMULATION | Ouvrir des positions fictives (ticket d'ordres) et suivre les stratégies du fonds. |
| `patrimoine` | PATRIMOINE | Gestion patrimoniale réelle ou fictive : comptes, mouvements. |
| `connaissances` | CONNAISSANCES | Apprendre : parcours du débutant à l'avancé (`/connaissances`), cours détaillés (`/connaissances/cours`), dictionnaire du quant (`/connaissances/dictionnaire`). Contenu statique, aucun calcul. |

Une page relève d'**une seule** catégorie (6 : `pilotage`, `modeles`, `classes_actifs`, `simulation`, `patrimoine`, `connaissances`). En cas de doute, la catégorie est tranchée par Léon-Paul, pas par l'implémenteur. Ajouter une 5ᵉ catégorie est un amendement de ce fichier, pas un changement de code isolé. Une catégorie sans entrée n'est pas rendue (pas d'en-tête orphelin).

**Arborescence (2026-10-24) :** `NavGroup` (`GROUPS`) = sous-dossier d'une catégorie ; `NavEntry.group` y range une entrée (vide = feuille posée sous la catégorie). Un dossier prend la place de sa première entrée (plus petit `order`). `nav_sections(path)` rend `entries` (liste plate : palette de commandes, état actif) et `nodes` (arbre : feuilles et dossiers, `active` = contient la page courante). Dossiers actuels : Pilotage → *Suivi des modèles*, *Signaux*, *Recherche*, *Données* ; Classes d'actifs → *Marchés*. Les pages en doublon se fusionnent dans une seule entrée (ex. `/data-freshness` redirige vers `/universe`, `/analyses` vers `/runs?vue=analyses` : l'Historique a deux vues, la liste des runs — avec un lien d'analyse détaillée par ligne — et les analyses transverses).

**Rendu (v3) :**
- Catégories et dossiers = boutons `aria-expanded` (`.sidebar-nav-heading`, `.nav-folder-btn`) qui montrent / cachent la `ul.nav-tree` suivante ; chevron 16 px qui tourne, guides d'indentation (`--lvl`), ligne active pleine largeur. L'état (clé → ouvert) est rangé dans `localStorage['patrick-nav-tree']` (`shell.js`), rejoué avant le premier rendu par le petit script de `base_v2.html` ; la branche de la page courante est toujours ouverte. Boutons « Tout replier / Tout déplier » au survol de l'en-tête. Clavier : ↑ ↓ Début Fin, → ouvre / entre, ← ferme / remonte. Rail replié : toutes les feuilles en icônes, un filet par catégorie.
- En-tête de section `.sidebar-nav-heading` : Inter 11px, 650, uppercase, `letter-spacing: 0.07em`, `--text-2`.
- Chaque lien porte l'icône de son slug (`webapp/icons.py::NAV_ICONS`, défaut `layers`) puis son libellé dans `.nav-label` ; `title` = libellé (info-bulle du rail replié).
- Liens : état actif `aria-current="page"` (fond `--brand-soft`, icône `--brand`, filet gauche `--brand`).
- État actif : `/` en égalité stricte, toute autre entrée par préfixe de segment (`/runs` s'allume sur `/runs/{id}/detail`) ; une page enfant déclarée dans `child_routes` allume aussi son entrée (`/targets/^VIX` → Univers, `/compare-runs` → Historique).
- Rail replié (bouton en pied de sidebar, persisté `localStorage['patrick-sidebar']`) : icônes seules, en-têtes réduits à un filet.
- < 1024px : tiroir hors-canevas ouvert par le bouton menu de la topbar, fermé par le voile ou Échap.

**Procédure obligatoire pour toute nouvelle page :**
1. Déclarer la route FastAPI dans `webapp/app.py` (le template étend `base_v2.html`).
2. Ajouter **une** `NavEntry` dans `NAV_ENTRIES` (slug unique, catégorie parmi les 4, `order` libre dans la catégorie) — ou, pour une page paramétrée non listée, l'ajouter à `child_routes` de l'entrée parente.
3. Ajouter la clé i18n `nav_<slug>` (fr + en) dans `webapp/i18n/core.py` si le libellé doit être traduit.
4. `pytest tests/webapp/test_nav_registry.py` doit rester vert : une route GET absente du registre et non déclarée non-page fait échouer `test_no_orphan_page_route`.

❌ **Interdit :** tout lien de navigation latérale écrit en dur dans un template, toute seconde liste de nav, toute logique d'état actif hors `nav_registry.is_active`. Les liens contextuels dans le contenu des pages ne sont pas de la nav latérale et restent hors registre.

**Fil de localisation (barre du haut) — seul fil d'Ariane de l'application :** `catégorie › entrée du registre`, déduit du chemin. Une page *enfant* (détail d'un run, fiche d'une cible, compte, comparaison) y ajoute ses maillons avec `{% block crumb_trail %}{{ crumb(libellé, lien) }}{% endblock %}` (macro `crumb` de `_components.html`) ; le dernier maillon est la page courante (non cliquable). ❌ Plus de `<nav class="breadcrumb">` dans le corps des pages : il doublait la barre du haut (et nommait encore « Poste » la synthèse).

---


---

## Textes et traductions

- **Aucun texte visible en dur** : gabarits `t('clé')` (FR + EN dans `webapp/i18n*.py`) ; scripts `window.I18N` (clés à lister dans `i18n.js_strings` ou dans le `*_JS_KEYS` du module) ; macros importées sans contexte (`_components.html`) `ui_t('clé')` (langue de la requête, posée par `LangMiddleware`).
- **Accords** : `mot(s)`, `mot(aux)` ou `(singulier|pluriel)` dans une chaîne s'accordent avec le dernier nombre passé avant eux (`webapp/i18n/plural.py`, `static/plural.js`, même règle ; français : pluriel à partir de 2, anglais : dès que ≠ 1). Toute chaîne accordée reçoit un nombre **avant** le mot, et un script qui remplit un texte passe par `PatrickPlural` (deux tests le vérifient). Restent avec « (s) » quelques messages composés par le domaine (`validation/`, `tracking/`, `fund/`…), écrits pour la ligne de commande.
- **Messages produits par le domaine** (`validation/`, `tracking/`, `fund/`… : français pour la ligne de commande) : traduits à l'affichage par `webapp/i18n/server.py` — `{{ message | tx }}` ou `t.tx(message)` dans un gabarit, gestionnaire d'erreurs HTTP et listes d'erreurs de formulaire déjà branchés. Un message sans règle reste en français (jamais perdu) : ajouter la règle + un cas dans `tests/webapp/test_i18n_server.py`.
- **Vocabulaire commun** (un terme = une traduction) : *Hausse forte / faible, Baisse forte / faible* (jamais « Forte baisse »), *Drawdown max*, *Tuning Optuna*, *Derniers runs*, *Stacking*, *Fonds / Fund*, *Ticket d'ordres / Order ticket*. Nombres, dates et devises suivent la langue de la page (`Intl`, pas de `fr-FR` en dur).

## Noms des instruments

- **L'interface montre le nom, jamais le symbole** : société et ETF → le nom seul (*Apple*, *LVMH*) ; futures, CFD, indices, volatilité, devises, cryptos, taux, séries macro → le genre en tête (*Future · Or*, *CFD · Apple*, *Indice · S&P 500*, *Devise · EUR/USD*, *Crypto · Bitcoin*, *Taux · Trésor US 10 ans*, *Macro · …*). Cible d'alpha : *Apple · α vs S&P 500*.
- **Le symbole reste l'identifiant** (URL, `value`, API, base) et se lit au survol : `title="{{ symbole }}"`. Registre : `config/instrument_names.py` (symbole → genre, nom FR, nom EN) ; règle serveur `webapp/instruments.py` ; navigateur `static/names.js` (`PatrickNames.label/name/tip`, `PK.inst` dans `analysis_kit.js`), alimenté par `<script id="instrument-names">` posé dans l'en-tête de `base_v2.html`, avant tout script de page.
- **Gabarits** : `{{ s | iname }}` (texte), `{{ s | iname_tip }}` (avec bulle), `{{ s | iname_h }}` pour une cellule assemblée par `~` puis `| safe` (déjà échappé, `str` ordinaire — voir le piège Markup). Position de fonds : `{{ p.symbol | iname(none, p.kind) }}` impose le genre ; instrument de règle : `instr_name(c.instrument)`.
- **Nouveau symbole dans l'univers** : l'ajouter au registre (`tests/webapp/test_instrument_names.py` échoue sinon). Symbole inconnu (Patrimoine, Simulation) : genre deviné d'après la forme (`=F`, `=X`, `-USD`, `^`), puis nom appris en arrière-plan chez Yahoo (`~/.patrick/instrument_names.json`, coupé par `PATRICK_INSTRUMENT_LOOKUP=0`).
- **Exceptions assumées** : les messages composés par le domaine (phrases traduites par `i18n_server`) et les noms de runs enregistrés gardent le symbole tel qu'il a été écrit.

## Mouvement

Dix-huit règles (ADR 0024), toutes portées par les jetons de `:root` et par `static/motion.js` ; aucune durée ni courbe en dur dans une règle de page.

| Règle | Jeton / mécanisme | Où |
|---|---|---|
| Entrées en ease-out ; déplacements en ease-in-out ; sorties en ease-in | `--ease-enter`, `--ease-move`, `--ease-exit` | partout |
| Pas de ressort aux transitions | aucune courbe ne dépasse [0, 1] (test) | partout |
| Menus déroulants 150-250 ms, sorties 20 % plus courtes | `--dur-menu` 200 / `--dur-menu-out` 160 (idem `--dur-pop`, `--dur-icon`, `--dur-page`) | menu « Parcourir », palette, popovers, boîtes |
| Popovers à 0,95, entrée depuis le déclencheur, sortie vers lui | `--pop-scale`, `--origin-x/y` posés par motion.js | glossaire, « ? », bulles des prédictions, boîtes de dialogue |
| Boutons à 0,97 à l'appui | `--press-scale` (propriété `scale`) | boutons, onglets, pastilles (pas les rangs de l'arborescence) |
| Lignes décalées de 30 ms | `--stagger`, `--i` | colonnes du menu, résultats de la palette, dossier ouvert, lignes dépliées, bandeaux |
| Du poids aux révélations | `--dur-reveal`, durée selon la hauteur, flou 4 px → 0 | panneau d'onglet, options avancées |
| Étire de 12 % ce qui bouge, même identifiant partagé | `--stretch` ; `.tab-ink`, `.nav-ink` (view-transition-name) | trait des onglets, repère de la barre latérale d'une page à l'autre |
| Ancien et nouvel état mêlés | `@view-transition` (fondu entre pages), cercle depuis le bouton de thème | navigation, changement de thème |
| Fondu d'icônes + flou | opacité + échelle 0,8 + flou 4 px | lune / soleil, cloche |
| Mouvements en courbe | axes x et y sur deux courbes | bandeaux de fin de run, bouton « haut de page » |
| Élastique aux limites | `--elastic` (propriété enregistrée), plafonné à 48 px | tableaux et barres d'onglets qui défilent, palette, menu |
| Pulsation de réussite | `patrickMotion.success(el)` (une fois, jamais en boucle) | bandeaux de confirmation, run terminé |

Garde-fous : un geste au clavier n'anime rien (`<html data-input="keyboard">`) ; `prefers-reduced-motion` coupe tout, y compris les transitions de page ; seules `opacity`, `transform`/`scale`/`translate` et `filter` sont animées (la colonne latérale repliée excepté).

**Onglets.** Une barre d'onglets tient sur une ligne qui défile (bords estompés quand des onglets sont hors champ, onglet courant ramené dans le champ) ; les onglets d'analyse (`.exp-tabs`) restent collés sous la barre du haut pendant qu'on lit un panneau long. Les onglets d'un run ne collent pas : l'index des sections (`.section-index`) occupe déjà cette place.

## Anti-Patterns (Do NOT Use)

- ❌ Emojis comme icônes — icônes Lucide via `icon()` uniquement (un seul jeu, un seul trait)
- ❌ Couleur littérale dans un gabarit ou un script (hors `patrick.css` jetons)
- ❌ Une `<canvas>` dessinée à la main dans une page : tout graphique passe par `PatrickPlot` (`chart_kit.js`)
- ❌ Un texte français en dur dans un gabarit, un script ou un libellé d'erreur affiché tel quel
- ❌ Vert / rouge / jaune décoratifs (réservés au sens) ; orange ailleurs que sur la série suivie, l'icône active et le focus
- ❌ Bordure ou filet autour d'une tuile ; capitales de style ; phrase en monospace
- ❌ Dégradé de couleur, ombre portée sous un panneau posé, animation d'entrée d'un panneau au chargement, flou décoratif (le flou ne sert qu'à faire passer un état à un autre : icône, popover, révélation)
- ❌ Taille de police, rayon ou hauteur de contrôle en dur : utiliser les échelles (`--fs-*`, `--radius*`, `--control-h`)
- ❌ Plus de deux niveaux de boutons côte à côte (un principal, un secondaire)
- ❌ Translation/zoom au survol de panneaux statiques (décale la mise en page)
- ❌ Changement d'état instantané (transitions de 120 ms) ; animation ignorant `prefers-reduced-motion`
- ❌ Focus invisible ; élément cliquable sans `cursor: pointer`
- ❌ Hero, CTA commerciaux, logos clients, tunnels

## Pre-Delivery Checklist

- [ ] Les deux thèmes vérifiés (capture sombre + clair)
- [ ] 320px, 375px, 768px, 1024px, 1440px ; aucun défilement horizontal de page (`scrollWidth == clientWidth`)
- [ ] Rail replié et tiroir mobile : aucun contenu masqué
- [ ] Contraste texte ≥ 4.5:1 sur `--bg` et `--surface` dans les deux thèmes ; palette des graphiques revalidée (`validate_palette.js`) si une série change
- [ ] Focus clavier visible ; palette utilisable au clavier seul
- [ ] Graphiques : redessin au changement de thème, texte net en HiDPI
- [ ] `pytest tests/webapp/test_nav_registry.py` vert

**Amendement du 2026-11-07 — 6ᵉ catégorie `connaissances` (demandée par Léon).** Section d'apprentissage : parcours en trois niveaux, cours rendus depuis `docs/cours/` (Markdown, formules en MathML), dictionnaire de 750 notions (lexique des bulles « ? » inclus). Classes CSS dédiées `kb-*` dans `static/knowledge.css` ; les composants existants (`card`, `data-table`, `table-scroll`, `queue-action`, `primary`) sont réutilisés. Voir `docs/adr/0018-section-connaissances.md`.

**Amendement du 2026-11-09 — v4 « Terminal ».** Refonte visuelle de toute l'application (jetons, coque, composants, CSS des pages, palette des graphiques) ; noms de classes et balisage inchangés. Voir `docs/adr/0019-design-v4-terminal.md`.

**Amendement du 2026-12-12 — passe de finition.** Audit des 35 pages, identité v4 inchangée : largeurs de l'Historique par classe, écart sous les titres, grille des KPI sans case grise, baisses en rouge, badges de catégorie neutres, capitales limitées aux tableaux et aux menus, plancher de 11 px, accords automatiques, états de run traduits, un seul « ? » par titre, `hidden` respecté. Garde-fous : `tests/webapp/test_ui_unslop.py`, `tests/webapp/test_i18n_plural.py`, `tests/js/plural.test.js`.

**Amendement du 2026-12-13 — v5 « Tuiles ».** Tuiles sans bordure, onglets d'espace, orange réservé à l'élément suivi, volet de repères sur la fiche d'un actif, pourcentages à la virgule. Noms de classes et jetons conservés. Voir `docs/adr/0039-design-v5-tuiles.md` ; garde-fous : `tests/webapp/test_ui_lot_a.py`, `test_ui_unslop.py`, `test_home_board.py`.
