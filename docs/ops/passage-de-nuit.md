# Passage de nuit : réveiller le PC, tout exécuter, le remettre en veille

Tâche Windows `Patrick-Nightly` (`patrick/scripts/schtasks_nightly.ps1`), qui lance `patrick/scripts/nightly_run.ps1`.

## Ce qu'elle fait, chaque jour à l'heure choisie (23 h par défaut, depuis le 30/10 ; 23 h 30 avant)

1. réveille le PC (veille ou veille prolongée) et attend le réseau ;
2. met PATRICK à jour (avance rapide sur `stable`, sautée si un entraînement tourne) ;
3. actualités (`patrick news refresh`), **avant** les prédictions : elles durent des heures (le passage
   du 26 au 27/10 avait été coupé à 6 h, en pleines prédictions, et l'étape « actualités » placée après n'avait donc jamais tourné ;
   la limite de durée de la tâche est supprimée depuis le 27/10) ;
   Suivent l'instantané des résultats d'entreprises, puis `patrick data options-snapshot` : la chaîne d'options du jour de 15 titres très
   échangés (une à deux minutes, environ 1,5 Mo par nuit). Aucune source gratuite n'en donne le passé : une nuit manquée est perdue ;
4. `scripts/daily_predict.py --funds-only` : seulement les prédictions dont un fonds a besoin (modèles retenus par un pilote
   automatique ou suivis par une règle manuelle ; environ 3 h), puis le **cycle du pilote automatique des fonds** (sélection, règles,
   ordres). Les ~2 000 prédictions de tous les modèles durent une douzaine d'heures : sans ce découpage, la nuit était interrompue
   avant le cycle (aucun cycle des 27, 28 et 29/10) et avant la sauvegarde et la synchro. Depuis l'ADR 0030, les prédictions des fonds
   comprennent les modèles des indices de volatilité lus par les fonds combinés « volatilité », et le cycle passe en deux temps : les fonds
   qui ne lisent pas d'agent RL, puis le rejeu des agents RL utiles (`rl/live.py`, quelques dizaines de secondes par agent) et les fonds
   combinés « RL » ;
5. sauvegarde de la base (`scripts/backup_db.py`), synchronisation OneDrive (`patrick sync auto`) ;
6. `scripts/daily_predict.py --skip-funds` : les autres prédictions, le jugement des anciennes et la dérive, en dernier ;
7. remet le PC en veille prolongée.

Chaque étape est indépendante : une étape en échec est notée dans `runs\nightly.log` et n'empêche pas les suivantes.

## Disque plein : la nuit s'arrête au lieu d'échouer 3 000 fois (15/11/2026)

Le 15/11/2026, `D:` était pleine (0 Go libre) : `daily_predict.py` a tenté 2 984 prédictions et enregistré 2 985 échecs `[Errno 28] No space left
on device` (« errno 28 » : le code d'erreur Windows/Python pour « plus de place »), sans rien arrêter ni prévenir. Le cache de variables
(`feature_cache`) avait atteint 315 Go pour un plafond de 150 Go : son nettoyage (l'*éviction* : supprimer les fichiers les moins récemment
lus) n'avait lieu qu'à la fin d'un entraînement.

Désormais, dans `daily_predict.py` (donc dans les deux étapes de prédiction de la nuit) :

- **avant la première prédiction, puis toutes les 25**, l'espace libre du disque de la racine de données est mesuré. Sous le **seuil** (5 Go),
  le cache de variables est ramené sous son plafond (`feature_cache_max_gb`, 150 Go) ; **jamais la base** (elle ne se modifie pas pendant
  qu'un worker vit). Si la place manque encore, les prédictions s'arrêtent avec **un seul message** dans `runs\daily_predict.log`
  (espace libre, seuil, ce que l'éviction a retiré, combien de prédictions n'ont pas été tentées) et le script se termine avec le **code de
  sortie 3** (visible dans `runs\nightly.log` : « termine (code 3) ») ; ni cycle du pilote automatique, ni dérive, ni rapport ne suivent
  (ils liraient des signaux périmés). Les étapes suivantes de la nuit (sauvegarde, synchro) restent indépendantes ;
- une erreur « disque plein » sur **une** prédiction arrête aussitôt la boucle (les suivantes échoueraient de même) ; elle n'est pas notée dans
  la base comme un échec du modèle (elle fausserait la suggestion « entrées perdues » du conseiller de relance) ;
- **à la fin de chaque exécution** de `daily_predict.py`, le cache de variables est ramené sous son plafond (une fois par exécution, donc deux
  fois par nuit). Le geste manuel reste `patrick storage evict` (`--feature-cache-gb 100` pour un plafond plus bas ; `--vol-cache-days 0`
  n'évince rien dans la base) ;
- l'écriture d'un instantané du magasin de données (`store/snapshot=…/*.parquet`) passe par un fichier temporaire puis un renommage : un
  disque plein ne laisse plus de fichier coupé sous le nom d'un vrai instantané. Les anciens fichiers coupés (par exemple
  `snapshot=2026-11-14\raw_FCX__a09f723cf153.parquet`, 986 828 octets au lieu d'environ 1,4 Mo, absent de l'index) ne sont pas supprimés
  automatiquement ; le prochain enregistrement du même contenu le remplace.

Le seuil se règle dans le fichier de réglages de la machine (`predict_min_free_gb`, en Go ; `0` désactive la mesure ; une valeur illisible
rend les 5 Go). Même idée que le plancher de 5 Go de la synchronisation entre PC (`FOLDER_MIN_FREE_BYTES`).

Limite connue : seule la racine de données est mesurée. Un composant déplacé ailleurs par une variable d'environnement
(`PATRICK_FEATURE_CACHE_ROOT`, `PATRICK_STORE_ROOT`) sur un autre disque n'est pas surveillé, mais une erreur « disque plein » y arrête
quand même la boucle.

## Une passe de prédictions par jour, pas une par processus (20/11/2026)

Une passe complète (les ~3 000 prédictions live) coûte une douzaine d'heures de processeur : le pool de variables est reconstruit (~15 s par
modèle) même quand aucune nouvelle barre n'est à écrire. L'app (au lancement, puis une fois par jour UTC) et la tâche `daily_predict.py` en
faisaient chacune une : le serveur restait à ~90 % du processeur, la base disputée par deux écrivains (journal : `serve-stable.log`).

Un marqueur partagé, `~/.patrick/live_pass.json` (qui, quand, avec quels chiffres), dit qui a terminé une passe complète ou qui en fait une :

- l'app ne refait pas la passe si une autre, terminée depuis moins de **12 h** ou en cours dans un processus vivant, existe (depuis le
  23/12/2026, une passe terminée ne dispense plus de rien si un modèle attend le calcul d'une clôture plus récente, voir plus bas) ; la page
  Prédictions montre alors les chiffres de cette passe-là. Le journal du serveur dit `passe live non refaite` ;
- `daily_predict.py` (sans `--funds-only` ni `--skip-funds`) fait de même et affiche `Prédictions non refaites`, **mais le cycle du pilote
  automatique, la dérive, l'AUC regroupée, le rattrapage et le rapport tournent comme d'habitude**. `--force-predictions` les refait quand
  même ;
- une passe interrompue (disque plein, exception, tâche tuée) ne compte pas : le marqueur « en cours » d'un processus mort est ignoré, et
  `finished_at` garde la dernière passe terminée.

Réglage : `PATRICK_LIVE_REFRESH_MIN_GAP_H` (12 par défaut ; `0` = toujours refaire, comme avant). Limite : les deux moitiés
`--funds-only` / `--skip-funds` de la tâche `Patrick-Nightly` ne marquent pas de passe complète ; un PC qui utilise ce découpage garde la passe
de l'app au lancement.

## Chaque modèle calculé une fois après chaque clôture (23/12/2026, ADR 0050)

La nuit du 21 au 22/12, l'app et la tâche de nuit ont calculé chacune les 848 modèles des fonds : 5,7 h de travail en double, pour des signaux
partant du même cours. Désormais :

- `predict_live` ne lit que des séances closes : pas de signal « en séance », ni pour une clôture que Yahoo n'a pas encore publiée, ni un jour
  où l'actif n'a pas coté. Exception : une paire de devises `=X`, dont la barre porte le cours du début de journée, est calculée dès minuit UTC ;
- la table `live_computed` note la dernière séance dont chaque modèle a écrit le signal. Une passe (app, `--funds-only`,
  `--skip-funds`, passe complète) **saute les modèles qui ont déjà la dernière clôture de leur marché**. Le journal dit
  `N modèle(s) déjà calculé(s) depuis la dernière clôture de leur marché : pas refaits`, et le résumé de la nuit les compte à part ;
- un modèle en échec ou dont la clôture manque à la source reste à faire : la passe suivante le reprend ;
- un actif n'est calculé que par un processus à la fois (`~/.patrick/patrick.db.live-locks/`, un petit fichier vide par actif ; le système libère
  le verrou d'un processus arrêté). L'autre passe continue avec l'actif suivant et y revient à la fin ;
- avant le cycle des fonds, sont repris une fois les modèles dont le marché a clôturé pendant la phase (cryptos et devises à minuit UTC), et
  ceux dont la clôture manquait à la source alors que d'autres actifs de la même place l'avaient.

Pour tout refaire : `python scripts/daily_predict.py --force-predictions`, combinable avec `--funds-only` et `--skip-funds`. La première passe
après la mise à jour calcule tout une fois (aucune trace encore). Les jours fériés ne sont pas connus : les modèles de la place fermée sont refaits à
chaque passe, sans rien écrire, même si une autre passe vient de finir.

## Cibles sautées par la passe

Un modèle dont la cible n'est pas exploitable n'écrit rien : une ligne `SKIP` au journal, pas d'échec compté, pas de relance proposée.

- **Cible arrêtée** (`StaleTargetError`) : plus de cotation depuis plus de 10 jours ouvrés (MTF=F).
- **Historique tronqué** (`ShortHistoryError`, 22/12/2026) : la cible cote toujours, mais le fournisseur n'en sert plus qu'un bout (CT=F depuis
  le 10/12, CC=F depuis le 18/12 : 1 à 3 barres). Toutes les variables manquaient, elles étaient remplacées par 0, et la passe écrivait chaque
  jour le même faux signal. Il faut désormais `min_train_rows` lignes étiquetées (100 par défaut, plus l'horizon), ce que l'entraînement
  exige déjà. Le dernier cours reste noté. Les barres manquées sont rattrapées quand l'historique revient (30 au plus par modèle).
- **Bornes de classe incalculables** (cours constant, benchmark tronqué) : ligne `NO SIGNAL`, pour la barre concernée seulement.

## Chaque série calculée une fois par passe (01/12/2026)

Constat : la tâche lancée le 30/11 à 23 h tournait encore le 01/12 à 16 h (2 105 modèles en 22,3 h, 38 s par modèle en moyenne). Le
profil d'un `predict_live` : 99 % du temps passe à reconstruire les pools de variables, et ce coût est **par série** (filtre de Kalman
≈ 3 s, exposant de Hurst glissant ≈ 2 s, filtre particulaire ≈ 0,7 s, pour chaque série et chaque pool). Or :

- chaque horizon d'une cible lit son propre jeu de séries (10 jeux distincts sur 10 modèles, pour chacune des trois cibles mesurées) : le
  cache disque, dont la clé est le cadre entier, ne servait jamais d'un horizon à l'autre, alors que la plupart des séries se répètent
  (XLF : 76 séries lues au total, 42 distinctes) ;
- chaque barre de rattrapage (1 500 à 2 000 certains jours, une passe plus longue qu'une journée en laisse derrière elle) reconstruit un
  pool complet « à sa date », pour chaque horizon, alors que tous les horizons de la cible rattrapent les mêmes jours.

Ce qui change :

- **mémoire par série** (`features/column_memo.py`), active seulement pendant `run_daily_predictions` : les morceaux de pool d'une série
  (techniques, pics, vol, cycles longs, modèles paramétriques) sont gardés et relus par les autres horizons et par leurs barres de rattrapage
  du même jour. La clé contient les octets exacts de la série (valeurs, index, type, nom), tous les réglages de variables, et pour les
  modèles paramétriques les bornes d'ajustement et le chemin de calcul (processus ou workers) : un morceau relu est celui que le calcul
  aurait redonné. Les variables qui croisent plusieurs séries (macro, Guida, contexte actions, texte, OHLC) sont toujours recalculées.
  Bornée à 1 Go (`PATRICK_PREDICT_MEMO_MB`), le moins récemment servi part d'abord ; le journal finit par
  `variables par série : N relues, M calculées` ;
- **réseaux à fenêtre** (GRU, LSTM...) : leurs barres de rattrapage, jamais écrites, ne reconstruisent plus un pool pour rien à chaque passe
  (depuis le 22/12/2026, ceux qui prédisent une valeur exacte, `__val`, aussi) ;
- **barres de rattrapage incomplètes** (22/12/2026) : une barre où une variable du modèle manque n'a jamais de ligne, et chaque passe la reprend
  tant qu'elle est parmi les 30 dernières manquantes, donc des mois pour un champion qui reste en titre. Les variables à fenêtre glissante
  « à la date t » (environ 15 % du coût d'un pool) sont maintenant calculées et lues d'abord ; s'il en manque une, la barre est abandonnée
  avant les modèles de volatilité (`engine.rolling_row_complete`). Causes vues : un indice à zéro exact (`NFCI_Leverage` du 2 au 8/12), l'exposant
  de Hurst d'un indice négatif, le z-score d'un taux directeur immobile ;
- **données brutes bornées** (`predict.RawCache`, 8 téléchargements) : le dictionnaire d'avant gardait les données de toutes les cibles
  jusqu'à la fin (5,6 Go de mémoire privée pour la tâche à mi-passe, sur un PC de 16 Go à 0,6 Go libre).

Mesure (01/12/2026, 45 champions de 5 cibles copiés de la vraie base, données figées, base et caches isolés, ancien et nouveau code en
alternance, pendant que la passe de nuit tournait) : **2 241 s → 1 169 s, 49,8 → 26,0 s par modèle (× 1,9)** ; × 1,2 à 1,4 pour une cible
sans rattrapage (HE=F, MSFT), × 1,9 à 2,5 avec trois jours à rattraper (XLF, SAF.PA). Les 1 824 lignes `prediction` écrites sont
identiques au bit près. Estimation pour une passe complète (3 386 modèles à 38 s) : **~36 h → ~19 h**, davantage les jours où le
rattrapage s'accumule, et une passe plus courte en laisse moins au lendemain.

Le cache disque garde exactement la même clé et le même contenu. Preuve que rien ne change dans les résultats :
`tests/live/test_predict_pass_memo.py` rejoue une passe (quatre champions, rattrapage, univers différents) avec et sans la mémoire et
compare toutes les colonnes de toutes les lignes `prediction`, au bit près ; `tests/features/test_column_memo.py` fait de même pour les pools.

## Cible dont Yahoo ne sert plus que la barre du jour (23/12/2026)

`CT=F` depuis le 10/12/2026, `CC=F` depuis le 18/12 : toute demande journalière, quelle que soit la période, ne rend plus que la dernière barre.
L'ingestion retrouve l'historique sans rien demander de plus à Yahoo (`history_repair.restore_target`) :

- **les clôtures** viennent du dernier instantané complet de la cible construit sous la même règle, puis des barres captées chaque jour
  (`store/_provider_bars.json`). Une cible servie en entier (plus de 250 barres) ne passe pas par là ;
- **refus** : plus de 10 jours entre deux vraies barres, ou aucun instantané complet sous la règle du run. La cible reste alors tronquée ;
- **l'OHLC** (ouverture, plus haut, plus bas, clôture) n'est dans aucun instantané. La copie du cache est complétée par chaque barre servie, et
  plus jamais remplacée par elle. Un modèle qui lit une volatilité `pk`, `gk`, `rs` ou `yz` de la cible n'écrit rien tant qu'il manque l'OHLC
  d'une séance dans sa fenêtre : ligne `NO SIGNAL` au journal (`live/ohlc_holes.py`). Les autres modèles de la cible prédisent.

Une barre enregistrée est le dernier cours capté ce jour-là, pas toujours la clôture officielle.

## Ce que Windows peut et ne peut pas faire

| Fin choisie (`-End`) | Le PC se rallume tout seul demain ? |
|---|---|
| `hibernate` (défaut), `sleep` | oui, si les « minuteurs de réveil » sont autorisés dans le plan d'alimentation (le script le vérifie) |
| `shutdown` (éteint complètement) | **non** : une tâche Windows ne peut pas allumer un PC éteint (seule une alarme de réveil du BIOS/UEFI le peut) |
| `none` | le PC reste allumé |

La session Windows doit rester ouverte (la veille prolongée la conserve).

## Sécurités

Le PC n'est remis en veille que si **PATRICK est fermé**, qu'**aucun entraînement ne tourne** et que **personne n'a touché au clavier ni à la
souris depuis 10 minutes** (`-IdleMinutes`). Sinon il reste allumé et le journal le dit. Un passage manqué (PC éteint à l'heure prévue)
part dès que le PC redémarre.

## Installer, tester, retirer (PowerShell, depuis `patrick\scripts`)

```powershell
.\schtasks_nightly.ps1                  # aperçu : n'installe rien, dit si le réveil automatique est autorisé
.\schtasks_nightly.ps1 -Install         # crée la tâche (autre heure : -At 22:45 ; autre fin : -End sleep)
.\nightly_run.ps1 -DryRun               # nuit à blanc : liste les étapes, ne lance rien
Start-ScheduledTask -TaskName Patrick-Nightly   # essai immédiat
.\schtasks_nightly.ps1 -Remove          # supprime la tâche
```

Les tâches `Patrick-DailyPredict` (prédictions seules), `Patrick-DailyDBBackup` et `Patrick-NewsRefresh` font chacune une partie de ces
étapes : inutile de les installer en plus (elles ne gênent pas, tout est idempotent).
