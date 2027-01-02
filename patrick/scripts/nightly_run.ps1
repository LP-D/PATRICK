<#
Passage de nuit de PATRICK : tout ce qui doit tourner chaque jour, puis (si rien d'autre ne tourne) mise en veille prolongee.

Lance par la tache Windows "Patrick-Nightly" (`schtasks_nightly.ps1 -Install`), qui reveille le PC a l'heure choisie.
Chaque etape est independante : une etape en echec est journalisee et n'empeche pas les suivantes.

Etapes, dans l'ordre :
  1. reseau       : attend la connexion (au reveil, le Wi-Fi met parfois une minute).
  2. mise a jour  : `python -m patrick.desktop update` (avance rapide sur la branche `stable`, sautee si un run se calcule).
  3. actualites   : `patrick news refresh` (une minute ou deux) ; AVANT les predictions, qui durent des heures (la tache etait coupee a 6 h,
                    sans limite depuis le 27/10) : placee apres, cette etape n'avait jamais tourne (journal du 26-27/10).
  3 bis. resultats : `patrick earnings snapshot` (instantane du jour du consensus des titres dont l'annonce approche) ; court.
  3 ter. options  : `patrick data options-snapshot` (chaines d'options du jour) ; une a deux minutes.
  4. predictions utiles aux fonds : `daily_predict.py --funds-only` = les modeles dont un fonds a besoin (retenus par un pilote automatique
                    ou suivis par une regle) puis le cycle du pilote automatique (positions, ordres). Environ 3 h.
  5. sauvegarde   : `scripts/backup_db.py` (copie de la base).
  6. synchro      : `patrick sync auto` (fusionne et publie vers le dossier OneDrive).
  7. autres predictions : `daily_predict.py --skip-funds` = les autres modeles (plus de 4 000 au 18/12, plus d'une journee) + jugement +
                    derive ; en dernier : les etapes 4 a 6 avaient toutes ete empechees par cette longue etape (journaux des 26-29/10).
                    Heure limite `--stop-at` (21 h 30, voir $StopAt) : la passe du 14/12 a dure jusqu'au 18/12 et Windows a refuse
                    les nuits des 15, 16 et 17/12 (instance deja en cours) : ni sauvegarde ni cycle des fonds. Les modeles les plus
                    en retard passent en premier, donc ce qui n'a pas ete fait passe en tete la nuit suivante.
  8. extinction   : voir ci-dessous.

Extinction (`-End`) : `hibernate` (defaut : le PC se rallumera tout seul a la prochaine echeance), `sleep`, `shutdown`
(attention : un PC eteint ne peut PAS etre reveille par une tache Windows) ou `none`. Elle n'a lieu QUE si :
  - PATRICK n'est pas ouvert et aucun entrainement ne tourne (processus `patrick.cli serve|worker`, `patrick.desktop launch`) ;
  - personne n'utilise le PC : aucune frappe ni mouvement de souris depuis `-IdleMinutes` minutes (10 par defaut).
Sinon le PC reste allume et le journal le dit.

Journal : `runs\nightly.log` (dossier du depot). Test sans rien lancer : `.\nightly_run.ps1 -DryRun`.
#>
param(
    [ValidateSet("hibernate", "sleep", "shutdown", "none")][string]$End = "hibernate",
    [int]$IdleMinutes = 10,
    [int]$NetworkWaitMinutes = 5,
    [string]$LogFile = "",
    [int]$RotateMB = 300,
    [switch]$DryRun
)

$ErrorActionPreference = "Continue"
$RepoDir    = Split-Path -Parent $PSScriptRoot
if (-not $LogFile) { $LogFile = Join-Path $RepoDir "runs\nightly.log" }
$VenvPython = Join-Path $RepoDir ".venv\Scripts\python.exe"
$Python     = if (Test-Path $VenvPython) { $VenvPython } else { (Get-Command python -ErrorAction Stop).Source }
Set-Location $RepoDir
$LogDir = Split-Path -Parent $LogFile
if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir | Out-Null }

# Rotation du journal (AM23 du 25/11) : au-dela de -RotateMB Mo (300), le journal courant est compresse en nightly-AAAAMMJJ-HHmm.log.gz
# avant la nuit et un nouveau commence ; les 4 dernieres archives sont gardees. Le journal pesait 2,8 Go le 25/11 (une ligne par prediction).
# La page Sante lit la fin du journal courant : la nuit qui commence y est entiere.
function Rotate-Log {
    if ($RotateMB -le 0 -or -not (Test-Path $LogFile) -or (Get-Item $LogFile).Length -lt ($RotateMB * 1MB)) { return }
    $archive = Join-Path $LogDir ("nightly-{0:yyyyMMdd-HHmm}.log.gz" -f (Get-Date))
    try {
        $in = [System.IO.File]::OpenRead($LogFile)
        try {
            $out = [System.IO.File]::Create($archive)
            try {
                $gz = New-Object System.IO.Compression.GZipStream($out, [System.IO.Compression.CompressionMode]::Compress)
                try { $in.CopyTo($gz) } finally { $gz.Dispose() }
            } finally { $out.Dispose() }
        } finally { $in.Dispose() }
        Remove-Item -LiteralPath $LogFile
        Get-ChildItem -Path $LogDir -Filter "nightly-*.log.gz" | Sort-Object Name -Descending | Select-Object -Skip 4 | Remove-Item -ErrorAction SilentlyContinue
    } catch {
        if (Test-Path $archive) { Remove-Item -LiteralPath $archive -ErrorAction SilentlyContinue }
    }
}
if (-not $DryRun) { Rotate-Log }

function Log([string]$message) {
    $line = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $message
    Write-Output $line
    Add-Content -Path $LogFile -Value $line -Encoding UTF8
}

function Step([string]$name, [string[]]$arguments) {
    Log "== $name : python $($arguments -join ' ')"
    if ($DryRun) { return }
    $started = Get-Date
    try {
        & $Python @arguments *>> $LogFile
        Log ("   termine (code {0}) en {1:N0} s" -f $LASTEXITCODE, ((Get-Date) - $started).TotalSeconds)
    } catch {
        Log "   ECHEC : $($_.Exception.Message)"
    }
}

function Wait-Network {
    Log "== reseau : attente de la connexion (au plus $NetworkWaitMinutes min)"
    if ($DryRun) { return }
    $deadline = (Get-Date).AddMinutes($NetworkWaitMinutes)
    while ((Get-Date) -lt $deadline) {
        try {
            $client = New-Object System.Net.Sockets.TcpClient
            $async = $client.BeginConnect("query1.finance.yahoo.com", 443, $null, $null)
            if ($async.AsyncWaitHandle.WaitOne(4000) -and $client.Connected) { $client.Close(); Log "   reseau disponible"; return }
            $client.Close()
        } catch { }
        Start-Sleep -Seconds 10
    }
    Log "   pas de reseau : les etapes qui en ont besoin echoueront et seront reessayees au prochain passage"
}

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class PatrickIdle {
    [StructLayout(LayoutKind.Sequential)] struct LASTINPUTINFO { public uint cbSize; public uint dwTime; }
    [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LASTINPUTINFO info);
    public static double IdleMinutes() {
        LASTINPUTINFO info = new LASTINPUTINFO(); info.cbSize = (uint)Marshal.SizeOf(info);
        if (!GetLastInputInfo(ref info)) return 0;
        return ((uint)Environment.TickCount - info.dwTime) / 60000.0;
    }
}
"@

function Patrick-Busy {
    # PATRICK ouvert (serveur, fenetre) ou entrainement en cours : on n'eteint rien.
    $busy = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        $_.CommandLine -match 'patrick\.cli (serve|worker)' -or $_.CommandLine -match 'patrick\.desktop launch' }
    return [bool]$busy
}

# Heure limite des "autres predictions" : 21 h 30, au moins 12 h apres le debut (lancee a 23 h, la nuit finit le lendemain a 21 h 30 ; lancee a
# la main a 2 h, le jour meme). La tache suivante (23 h) n'est plus refusee par Windows parce que celle-ci tourne encore.
$StopAt = (Get-Date).Date.AddHours(21.5)
if ($StopAt -lt (Get-Date).AddHours(12)) { $StopAt = $StopAt.AddDays(1) }
$StopAtIso = $StopAt.ToString("yyyy-MM-dd'T'HH':'mm':'sszzz", [System.Globalization.CultureInfo]::InvariantCulture)

Log "===== passage de nuit (fin : $End, inactivite requise : $IdleMinutes min)$(if ($DryRun) { ' [SIMULATION]' })"
Wait-Network
Step "mise a jour"  @("-m", "patrick.desktop", "update")
# Cinq titres temoins : si Yahoo a change de format, le journal et /sante le disent avant la longue passe. Quelques secondes ; n'arrete rien.
Step "cours temoins" @("-m", "patrick.cli", "data", "canary")
# Les nouvelles d'abord : courtes, alors que les predictions durent des heures.
Step "actualites"   @("-m", "patrick.cli", "news", "refresh")
# Instantane du jour du consensus, des vendeurs a decouvert et des options des titres dont l'annonce approche : le seul moyen d'avoir un historique
# date avec des sources gratuites (page /resultats). Court ; sans titre suivi, il ne fait rien.
Step "resultats instantanes" @("-m", "patrick.cli", "earnings", "snapshot")
# Chaines d'options du jour (page /volatilite) : aucune source gratuite n'en donne le passe, une nuit manquee est perdue. Une a deux minutes.
Step "options du jour" @("-m", "patrick.cli", "data", "options-snapshot")
# Les predictions de tous les modeles durent plus d'une journee (plus de 4 900 au 18/12) : d'abord celles dont les fonds ont besoin et leur cycle,
# puis sauvegarde et synchro, et seulement apres le reste (une nuit interrompue ne laisse plus les fonds sans cycle).
$Predict = Join-Path $RepoDir "scripts\daily_predict.py"
$PredictLog = Join-Path $RepoDir "runs\daily_predict.log"
# Le 21/11 cette phase s'est arretee au milieu d'une prediction, sans trace (code 1), avant le cycle des fonds. daily_predict.py ecrit le
# marqueur ci-dessous quand le cycle est alle au bout ; s'il manque ou date d'un autre jour, la phase est relancee UNE fois (le cycle est
# idempotent, les ordres deja passes ne sont pas refaits).
$FundsStamp = Join-Path $RepoDir "runs\funds-cycle.json"
function Funds-Cycle-Done {
    if (-not (Test-Path $FundsStamp)) { return $false }
    try { return ((Get-Content $FundsStamp -Raw | ConvertFrom-Json).day -eq (Get-Date -Format "yyyy-MM-dd")) } catch { return $false }
}
if (-not $DryRun) { Remove-Item $FundsStamp -ErrorAction SilentlyContinue }
$FundsArgs = @($Predict, "--base-dir", $RepoDir, "--log-file", $PredictLog, "--funds-only", "--funds-stamp", $FundsStamp)
Step "predictions utiles aux fonds et pilote automatique" $FundsArgs
if (-not $DryRun -and -not (Funds-Cycle-Done)) {
    Log "   cycle des fonds non atteint : reprise unique de la phase"
    Step "predictions utiles aux fonds et pilote automatique (reprise)" $FundsArgs
}
# Historique des cours (ADR 0041) : retire les versions dont plus rien n'a besoin, avant la sauvegarde qui demande de la place. Eteint par
# defaut : `patrick storage prune-prices --nightly` l'allume sur ce PC. Ne fait rien si un entrainement tourne.
Step "historique des cours" @("-m", "patrick.cli", "storage", "prune-prices", "--auto")
Step "sauvegarde"   @((Join-Path $RepoDir "scripts\backup_db.py"))
Step "verification de la sauvegarde" @("-m", "patrick.cli", "storage", "verify-backup")
Step "signaux regroupes" @("-m", "patrick.cli", "audit", "signal")
Step "synchronisation" @("-m", "patrick.cli", "sync", "auto")
Step "autres predictions" @($Predict, "--base-dir", $RepoDir, "--log-file", $PredictLog, "--skip-funds", "--stop-at", $StopAtIso)
# Releves de courtier deposes dans le dossier surveille (FO20 du 25/11, reglages import_folder et import_account ; sinon ne fait rien).
Step "import des releves" @("-m", "patrick.cli", "wealth", "import-folder")
# Alertes de prix et de changement de signal (FO16 du 25/11) : `patrick alerts add ...` ; sans alerte, ne fait rien.
Step "alertes" @("-m", "patrick.cli", "alerts", "check")
# Resume du matin pour telephone (FO28 du 25/11, reglage morning_folder ; sinon ne fait rien).
Step "resume du matin" @("-m", "patrick.cli", "morning")
# Re-entrainement automatique des runs conseilles (FO9 du 25/11), dans le budget hebdomadaire `auto_retrain_per_week` (0 par defaut :
# ne fait rien). En dernier : les jobs partent apres les predictions, jamais en concurrence avec elles.
Step "reentrainement automatique" @("-m", "patrick.cli", "retrain", "auto")

if (-not $DryRun) { & $Python -m patrick.cli notify-night *>> $LogFile }     # resume Windows seulement s'il y a quelque chose a signaler (A15)
if ($End -eq "none") { Log "== fin : aucune extinction demandee"; return }
if (Patrick-Busy) { Log "== fin : PATRICK est ouvert ou un entrainement tourne : le PC reste allume"; return }
$idle = [PatrickIdle]::IdleMinutes()
if ($idle -lt $IdleMinutes) { Log ("== fin : quelqu'un utilise le PC (inactif depuis {0:N1} min, il en faut {1}) : le PC reste allume" -f $idle, $IdleMinutes); return }
Log "== fin : mise en $End du PC"
if ($DryRun) { return }
switch ($End) {
    "hibernate" { & shutdown.exe /h }
    "sleep"     { & rundll32.exe powrprof.dll,SetSuspendState 0,1,0 }
    "shutdown"  { & shutdown.exe /s /t 120 /c "PATRICK : passage de nuit termine (annulation : shutdown /a)" }
}
