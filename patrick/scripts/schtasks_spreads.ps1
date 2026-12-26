<#
Releve quotidien des ecarts achat-vente (QT10) : tache Windows "Patrick-Spreads" pour `patrick fund spread-record`.

Un passage par jour ouvre, a 16 h 30 (heure de Paris : l'Europe et les Etats-Unis sont en seance), ajoute les ecarts de Yahoo a
~/.patrick/spread_history.csv. Au bout d'un mois : `patrick fund spread-report`. Aucun frais n'est change, la base n'est pas ouverte.

Utilisation (PowerShell, depuis n'importe ou) :
    .\schtasks_spreads.ps1                    # n'installe RIEN : affiche la tache qui serait creee
    .\schtasks_spreads.ps1 -Install           # cree (ou remplace) la tache pour l'utilisateur courant
    .\schtasks_spreads.ps1 -Remove            # supprime la tache
    .\schtasks_spreads.ps1 -Install -At 16:00 # autre heure

Un passage manque (PC eteint) n'est PAS rattrape : hors seance, il ne mesurerait rien.
#>
param(
    [switch]$Install,
    [switch]$Remove,
    [string]$At = "16:30"
)

$ErrorActionPreference = "Stop"
$TaskName   = "Patrick-Spreads"
$RepoDir    = Split-Path -Parent $PSScriptRoot
$LogFile    = Join-Path $RepoDir "runs\spread_record.log"
$VenvPython = Join-Path $RepoDir ".venv\Scripts\python.exe"

if ($Remove) {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Output "Tache $TaskName supprimee."
    } else {
        Write-Output "Tache $TaskName absente : rien a supprimer."
    }
    return
}

if (Test-Path $VenvPython) {
    $PythonExe = $VenvPython
} else {
    $PythonExe = (Get-Command python -ErrorAction Stop).Source
}

function Quote([string]$s) { "'" + ($s -replace "'", "''") + "'" }
$Command   = "& $(Quote $PythonExe) -m patrick.cli fund spread-record *>> $(Quote $LogFile)"
$Arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -Command `"$Command`""

Write-Output "Tache      : $TaskName (lundi a vendredi, $At)"
Write-Output "Commande   : powershell.exe $Arguments"
Write-Output "Dossier    : $RepoDir"
Write-Output "Journal    : $LogFile"
$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
Write-Output ("Etat actuel: " + $(if ($existing) { "deja installee ($($existing.State))" } else { "non installee" }))

if (-not $Install) {
    Write-Output ""
    Write-Output "Rien n'a ete installe. Pour creer la tache : .\schtasks_spreads.ps1 -Install"
    Write-Output "Test immediat apres installation       : Start-ScheduledTask -TaskName $TaskName"
    return
}

$LogDir = Split-Path -Parent $LogFile
if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir | Out-Null }
$action   = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $Arguments -WorkingDirectory $RepoDir
$trigger  = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At $At
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 15)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force `
    -Description "PATRICK : releve quotidien des ecarts achat-vente, en seance." | Out-Null
Write-Output ""
Write-Output "Tache $TaskName installee (lundi a vendredi, $At). Test immediat : Start-ScheduledTask -TaskName $TaskName"
