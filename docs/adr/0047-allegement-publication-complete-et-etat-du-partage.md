# ADR 0047 — Publication complète une fois par mois (allègement, coupé par défaut) et état de l'échange dans Réglages

Date : 2026-12-20. Statut : **proposée** ; le code est prêt, le réglage est **coupé par défaut**, et son activation revient à Léon (voir
« À décider »). Code : `sync/core.py` (`KEY_SYNC_LIGHT`, `light_mode`, `_min_push_hours`, `next_full_push`, `record_pass`, branche
« push » de `auto`), `sync/exchange_view.py`, `sync/packets.py` (`_full_share`), `cli.py` (`sync setup --light`, `sync status`, `sync auto`),
`webapp/routes/settings.py` (`/fragments/reglages/echange`), `webapp/templates/_share_exchange.html`. Tests :
`tests/sync/test_sync_light.py`, `tests/webapp/test_settings_exchange.py`, `tests/webapp/test_i18n_server.py`.
Étape 3 de la conception `docs/superpowers/specs/2026-12-12-envoi-par-run-design.md` (§13), après l'envoi (étape 1, PR 153) et la
réception (étape 2, PR 157). Complète l'ADR 0020 (partage en clair) et l'ADR 0041 (publication limitée aux cours cités).

## Contexte

Avant l'échange par lots, la **publication complète** (`sync push` / `sync auto`) était le seul moyen de faire passer un run d'un PC à
l'autre. Elle part au plus une fois toutes les 24 h, et chaque passage horaire calcule l'empreinte de toute la base pour savoir si
quelque chose a changé. La dernière publication de l'autre PC avait écrit 10,8 Go, dont 8 Go de base (§2 de la conception).

Depuis les étapes 1 et 2, les runs, leurs modèles, les cours qu'ils citent et les champions voyagent par **lots** : un petit fichier par
lot de runs terminés, écrit toutes les heures, reçu au passage suivant. La publication complète ne sert presque plus qu'à :

- donner un point de départ à un nouveau PC ;
- transporter quatre tables qui ne partent pas par lots (`sync_merge.FULL_ONLY`) : liste de suivi (`watchlist`), notes de recherche
  (`research_note`), symboles exclus (`excluded_symbol`) et référence de dérive des champions (`drift_feature_reference`) ;
- servir de repli quand un lot est abîmé (§12 de la conception, « Lot abîmé sur le Drive »).

La moitié « limitée aux cours cités » de l'allègement existe déjà : depuis l'ADR 0041 (PR 158), la publication complète ne copie que
les versions de cours citées par un run (`_publish_tree`, `trackdb.cited_snapshots`). Il ne restait que le rythme.

Second constat : **ce qui se passe dans l'échange ne se voyait nulle part**. Le motif d'un report n'était écrit que dans
`logs/sync.log`. Le cas le plus courant, Google Drive arrêté, ne passait même pas par `auto` : la ligne de commande s'arrêtait avant. Et
la ligne d'état de Réglages affichait alors « Partage : vide », comme pour un dossier neuf. C'est la situation de ce PC depuis plusieurs
jours (rapport du 19/12).

## Décision

### 1. Allègement : une publication complète tous les 30 jours, derrière un réglage coupé

- Nouveau réglage `sync_light` (`patrick sync setup --folder "<dossier partagé>" --light`, `--no-light` pour l'éteindre), **coupé par défaut**. Le dossier doit être
  joignable (Google Drive lancé), sinon `setup` répond « Dossier introuvable » sans rien enregistrer.
- Il ne prend effet que si deux conditions sont réunies. Sinon il est « demandé, sans effet » et le motif est affiché :
  - l'**échange par lots est actif** (`packets_off` sinon) : sans lots, les runs n'auraient plus que la publication du mois pour voyager ;
  - le **patrimoine est passé à la fusion** (`wealth_not_merged` sinon) : avec l'ancien partage, le PC de référence publie le patrimoine
    dans la base complète.
- Actif, il porte le délai entre deux publications complètes à 30 jours (`LIGHT_FULL_PUSH_DAYS`). Si `sync_min_push_hours` est plus
  long, c'est lui qui compte. `--min-push-hours`, donné à la main, garde la priorité : `patrick sync auto --min-push-hours 0` publie
  tout de suite.
- Avant le jour dû, le passage horaire **ne calcule plus l'empreinte de la base** et **ne note aucun report** : l'attente est voulue, et
  une ligne « trop tôt » toutes les heures noierait les vrais motifs dans le journal et dans Réglages. Les lots, la réception, les fonds
  et le patrimoine continuent à chaque passage. `sync status` et la ligne « À faire » de Réglages suivent la même règle : pas de
  « publier ce PC » avant le jour dû, alors qu'un run neuf l'aurait rallumée à chaque fois pendant 30 jours.
- Pas de migration de schéma. Une montée de version ferait attendre tous les lots de ce PC sur l'autre PC tant qu'il n'est pas à jour.

### 2. Chaque passage de `sync auto` est noté

`sync_last_pass.json`, à côté de `sync_state.json`, garde le dernier passage de chaque sorte (envoi, réception, les deux). Il contient
la date, les actions, les lignes reportées et un **code de motif** (`share_missing`, `training`, `not_merged`, `busy`, `disk_low`…, sinon
`other`). Il garde aussi la date depuis laquelle ce même motif dure.

C'est un fichier séparé, écrit d'un bloc (fichier temporaire puis remplacement), jamais par `save_state`. Une écriture ratée ne touche
donc pas l'état de la synchronisation. La ligne de commande y note aussi « dossier partagé introuvable », vu avant d'appeler `auto`.

### 3. Réglages > Partage montre l'échange

Un bloc « Échange avec les autres PC », chargé après l'affichage de la page (`lazy_block`), montre :

- les motifs de report en cours et depuis quand ils durent ;
- le dernier envoi ;
- les runs en attente ;
- les lots reçus ;
- la date et le rythme de la publication complète, et l'état de l'allègement ;
- les cinq derniers lots reçus ;
- le dernier passage.

Il ne lit que les fichiers d'état de ce PC (`sync_packets_cache.json`, `sync_state.json`, `sync_last_pass.json`) et deux petites tables
(`sync_received`, `sync_champion_pending`). La base est ouverte en lecture seule. Il ne touche jamais au dossier partagé : sur un Drive
arrêté, lister le partage peut bloquer longtemps. Le réglage `sync_light` n'y est qu'affiché, sans interrupteur : l'allumer est une
décision, pas un geste du quotidien.

La ligne d'état dit « Partage : introuvable (Google Drive est-il lancé ?) » au lieu de « vide » quand le dossier n'existe pas.

### 4. Un dossier partagé absent n'efface plus le cache de l'envoi

`packets._full_share` lisait un dossier absent comme un partage vide et effaçait du cache local la liste des runs déjà partis. Il lève
maintenant une erreur : le passage est reporté, le cache reste intact. Avant, tous les runs d'ici passaient pour « en attente », et la
base du partage (8 Go) devait être relue au retour du Drive.

## Conséquences

- **Écriture sur le Drive** : une publication complète tous les 30 jours au lieu d'une par jour. Les runs continuent de partir dans
  l'heure par lots.
- **Ce qui ne voyage plus qu'une fois par mois**, allègement actif :
  - les quatre tables `FULL_ONLY` : une note de recherche, un symbole exclu ou une ligne de la liste de suivi n'arrive sur l'autre PC
    qu'à la publication suivante ;
  - la référence de dérive d'un nouveau champion. L'autre PC la recalcule aussi au prochain entraînement du champion (§12) ;
  - le repli pour un lot abîmé : un lot illisible retient les suivants de son PC jusqu'à la publication suivante, ou jusqu'à une
    publication forcée ;
  - un champion mis de côté (`sync_champion_pending`) dont le run n'arrive que par la publication complète.
- **`prune-share`** (ADR 0041) ne retire jamais un fichier que le manifeste du partage annonce encore. Avec une publication par mois, le
  manifeste vieillit, et la commande retire moins de fichiers. Avant la purge prévue vers le 28/12, il faudra une publication forcée
  (`patrick sync auto --min-push-hours 0`, Drive lancé ; s'il répond qu'il n'y a rien de neuf : `patrick sync push --to "<dossier partagé>"`).
- **Rien n'a été supprimé.** Aucune purge n'est prévue par ce changement. Toute purge future doit :
  - garder ce que lisent `explain`, `history_repair` et `data_explorer` ;
  - viser aussi le partage. Sinon la fusion suivante recopie ce qui a été retiré ici.
- **Sans allègement**, rien ne change : publication au plus une fois par jour, empreinte calculée à chaque passage. Seuls s'ajoutent le
  fichier `sync_last_pass.json`, le bloc de Réglages et la ligne « introuvable ».
- **Non essayé de bout en bout** : Google Drive est arrêté sur ce PC. Les tests utilisent une base et un faux partage temporaires, et
  l'aperçu une base de démonstration.

## À décider (Léon)

1. **Allumer l'allègement**, PC par PC : `patrick sync setup --folder "<dossier partagé>" --light`. À faire après la fusion de la PR, une fois :
   - les deux PC à jour ;
   - l'échange par lots allumé sur l'autre PC (au 14/12, il n'avait encore rien envoyé) ;
   - Google Drive relancé.

   Réglages > Partage dit ensuite si l'allègement est actif, ou pourquoi il ne l'est pas.
2. **Accepter le délai d'un mois** pour les quatre tables `FULL_ONLY` et le repli des lots abîmés. Sinon, laisser le réglage coupé :
   le rythme quotidien ne change pas. Allumé, `sync_min_push_hours` ne peut qu'allonger le délai, jamais le raccourcir sous 30 jours.
3. **Séparément**, donner l'accord pour la purge du partage vers le 28/12. Elle doit être précédée d'une publication forcée.
