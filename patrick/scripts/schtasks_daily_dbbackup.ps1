<#
Phase 6 -- sauvegarde periodique de la base SQLite de suivi : commande de
planification Windows pour `scripts/backup_db.py`.

CE FICHIER NE S'EXECUTE PAS TOUT SEUL AU SENS "installe la tache" -- il
DOCUMENTE la commande `schtasks /create ...` a lancer manuellement (une
fois) pour creer la tache planifiee. Il n'a jamais ete execute par l'agent
qui l'a redige (meme consigne explicite que pour
`schtasks_daily_predict.ps1`, branche feature/scheduled-inference : "NE
L'EXECUTE PAS toi-meme").

Prerequis avant de lancer la commande ci-dessous :
- Lancer ce script depuis le checkout de deploiement : les chemins de la
  commande sont deduits de son emplacement. Une tache deja installee n'est
  pas modifiee (rien n'est cree ici).
- La base source est lue via $PATRICK_DB_PATH ou, a defaut,
  ~/.patrick/patrick.db (voir `tracking/db.py::default_db_path`) -- pas
  besoin de --source explicite si la tache tourne sous le meme utilisateur
  que le serveur/worker.
- Destination par defaut : le dossier backups de la racine de donnees (~/.patrick/backups/
  sans reglage ; voir `patrick data status`), cree si absent, volontairement HORS du depot git.
  Le journal de la tache reste dans le dossier maison (~/.patrick/logs/) : il doit rester
  ecrivable meme si le disque de donnees est debranche.
- L'heure choisie (23:30) est apres la fenetre habituelle d'inference
  quotidienne (`Patrick-DailyPredict`, 22:05, cf. schtasks_daily_predict.ps1)
  pour sauvegarder une base qui inclut deja les predictions live du jour.
#>

$RepoDir    = Split-Path -Parent $PSScriptRoot
$PythonExe  = "$RepoDir\.venv\Scripts\python.exe"
$ScriptPath = "$RepoDir\scripts\backup_db.py"
if (-not (Test-Path $PythonExe)) { $PythonExe = (Get-Command python -ErrorAction Stop).Source }

Write-Output "Commande schtasks (a executer manuellement, PAS par ce script) -- copier-coller"
Write-Output "telle quelle dans une invite cmd.exe ou PowerShell (les guillemets internes sont"
Write-Output "deja echappes pour /tr, qui attend UNE seule chaine cmd.exe) :"
Write-Output @"

schtasks /create /tn "Patrick-DailyDBBackup" /tr "\`"$PythonExe\`" \`"$ScriptPath\`" --log-file \`"%USERPROFILE%\.patrick\logs\backup.log\`"" /sc daily /st 23:30 /ru "%USERNAME%" /rl LIMITED /f

"@

Write-Output "Verification apres creation :"
Write-Output "  schtasks /query /tn `"Patrick-DailyDBBackup`" /v /fo LIST"
Write-Output ""
Write-Output "Test manuel immediat (sans attendre 23:30) :"
Write-Output "  schtasks /run /tn `"Patrick-DailyDBBackup`""
Write-Output ""
Write-Output "Suppression :"
Write-Output "  schtasks /delete /tn `"Patrick-DailyDBBackup`" /f"
Write-Output ""
Write-Output "Notes :"
Write-Output "  /sc daily /st 23:30      -> tous les jours a 23:30 (apres l'inference quotidienne 22:05)."
Write-Output "  /ru `"%USERNAME%`"         -> tourne sous l'utilisateur courant (necessite session ouverte"
Write-Output "                             OU /rp <mot de passe> pour tourner hors session -- NON inclus"
Write-Output "                             ici volontairement, a fournir interactivement par l'utilisateur,"
Write-Output "                             jamais en clair dans un script versionne)."
Write-Output "  /rl LIMITED              -> privileges standard (pas besoin d'admin pour ce script)."
Write-Output "  /f                       -> ecrase une tache existante du meme nom sans prompt de confirmation."
Write-Output "  --log-file               -> le Planificateur de taches ne capture pas la sortie standard par"
Write-Output "                             defaut ; ce fichier est la seule trace fiable en cas d'echec."
Write-Output "  Retention                -> backup_db.py purge desormais automatiquement, apres chaque"
Write-Output "                             sauvegarde reussie, les fichiers patrick_backup_*.db de plus de"
Write-Output "                             30 jours dans --backup-dir (voir --retention-days, 0 pour"
Write-Output "                             desactiver) -- pas besoin de purge separee cote PowerShell."
