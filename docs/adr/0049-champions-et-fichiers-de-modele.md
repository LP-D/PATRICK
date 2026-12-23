# ADR 0049 — Un champion garde son fichier de modèle

Date : 2026-12-23. Statut : proposée (restauration à appliquer par Léon). Code : `sync/merge.py` (`_can_take_the_title`, `_merge_champions`,
`_apply_pending`), `sync/core.py` (`_point_nowhere`), `sync/packets.py` (`send`), `tracking/export.py` (`_model_path`),
`tracking/champions.py` (`prune_run`), `tracking/health.py` (`_champion_models`), `sync/model_restore.py`, `cli.py`
(`patrick champions restore-models`).
Tests : `tests/sync/test_sync_champion_models.py`, `tests/sync/test_model_restore.py`, `tests/tracking/test_model_files.py`,
`tests/tracking/test_health_and_weekly_report.py`.

## Constat (22/12/2026, base et partage lus seulement)

432 des 5 601 champions en titre n'ont pas leur fichier de modèle sur le PC 1. Ils ne prédisent plus, et rien ne le montrait : la passe
des prédictions saute un modèle sans fichier sans le compter en échec. Trois causes.

- **394 : jamais arrivés, par les lots 1 à 14 du PC 2**, écrits d'un trait le 18/12 à 10 h 02 UTC. Les lots 1 à 15 portent 704 runs et aucun modèle : `models.included`
  vaut 0, chaque fichier est noté introuvable chez l'expéditeur. Ces lots ont été écrits par une copie de PATRICK plus ancienne que celle
  qui entraînait (schéma 71 pour des runs entraînés sous le schéma 72). Un chemin relatif (`runs/...`) se cherche dans le dossier du code
  qui tourne : cette copie ne voyait sans doute pas les entraînements de l'autre (à confirmer sur le PC 2). Depuis le lot 19 (12 h 33 UTC), l'expéditeur est à jour et les
  modèles arrivent.
  La réception acceptait un run sans modèle et couronnait son champion. 148 cellules ont ainsi perdu un champion qui avait son fichier
  (141 remplacements le 18/12, 27 le 19/12 par un lot qui couronnait des runs déjà reçus, dont 20 cellules deux fois).
- **7 : écrasés puis supprimés** (CL__val à six horizons, ^EVZ h10). Deux runs de la même configuration écrivent dans le même dossier, sous
  le même nom. Le second a écrit par-dessus le modèle du premier, a perdu son duel, et son élagage a supprimé le fichier commun.
  DGS10 h1 a gardé le fichier du second : son modèle n'est pas celui que la base décrit.
- **31 : dossier d'entraînement disparu** (24 alpha ^STOXX50E d'octobre ; AGG, EWJ, EWD, MUB, EWP h1 ; AMZN h7 et h10). Ni ce PC ni le
  partage n'ont le fichier. La cause exacte n'est pas prouvée : ces runs venaient d'une copie du projet qui n'existe plus ici.

Aucun ménage n'a effacé ces fichiers. Les lots 23 et suivants ne risquent rien : chaque essai reçu a son propre dossier.

## Décision

1. **Un champion reçu sans son modèle ne remplace personne.** Il attend dans `sync_champion_pending`, réessayé à chaque réception. Une
   cellule que personne ne tient l'accepte quand même : rien n'est perdu, et Santé le montre. La fusion complète suit la même règle : les
   champions qui en remplacent un autre attendent que les modèles soient copiés. Une coupure entre les deux laisse le champion d'ici, et
   un modèle n'a son nom qu'une fois copié en entier.
2. **Un run fusionné sans son modèle reçoit un chemin qui ne mène à rien**, comme par un lot. Son chemin relatif pouvait désigner ici le
   modèle d'un autre run.
3. **L'envoi dit combien de modèles il n'a pas trouvés**, et depuis quel dossier (Réglages > Partage). Le run part quand même : ses
   résultats restent utiles. Le dossier local d'un modèle introuvable ne sort plus du PC : le nom d'utilisateur qu'il porte parfois
   faisait refuser toute la publication.
4. **Un run n'écrase plus le modèle d'un autre** : la fin de l'identifiant du run est toujours dans le nom du fichier, même si le nom
   habituel est libre. C'est peut-être celui que cite un champion dont le fichier a disparu : le ré-entraîner lui donnerait, sans rien
   dire, le modèle de son challenger. L'élagage ne supprime plus un fichier qu'un autre essai cite encore.
5. **Santé compte les champions sans fichier** : « à surveiller » dès le premier, « à corriger » à partir d'un sur cent. Il compte aussi
   les champions reçus qui attendent leur modèle.
6. **`patrick champions restore-models`** cherche les fichiers manquants dans la publication complète. Elle simule par défaut. Un modèle
   n'est rapporté que si son contenu porte son empreinte et si sa fiche décrit l'essai d'ici. Rien n'est remplacé ni supprimé.

## Écarté

- Couronner et laisser Santé alerter : le champion d'ici, qui savait prédire, aurait déjà perdu son titre.
- Refuser le lot entier ou retenir le run chez l'expéditeur : la publication complète, faite par la même copie, l'enverrait sans modèle.
- Ne corriger que l'élagage : le fichier serait resté, mais avec le modèle du perdant. Une erreur silencieuse est pire qu'un manque.
- Enregistrer des chemins absolus : cela n'aurait pas sauvé les 31 dossiers disparus, et tous les anciens runs resteraient relatifs.

## Conséquences

- La restauration doit précéder la prochaine publication complète de ce PC : ne voyant pas ces 394 modèles, elle les retirerait de l'index
  du partage. Les fichiers y resteraient, mais plus rien ne dirait à quel run ils appartiennent, jusqu'à la publication suivante du PC 2.
- Les 38 autres demandent de retrouver le dossier sur l'autre PC, ou un nouvel entraînement. DGS10 h1 demande un nouvel entraînement.
- Les 148 champions remplacés ne reprennent pas leur titre : leurs remplaçants, une fois restaurés, sont les plus récents. Ils sont
  toujours dans la base avec leur fichier.
