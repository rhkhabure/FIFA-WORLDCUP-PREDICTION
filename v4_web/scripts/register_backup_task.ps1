# Register (or update) a daily Windows Task Scheduler job that backs up the
# football and NBA prediction databases (plan WS0.7).
#
#   pwsh v4_web/scripts/register_backup_task.ps1 -OutputDir C:\Users\me\Documents\MeliosDira-backups
#
# Runs as the current user (no admin needed), daily at -Time. If the laptop is
# asleep or off at that time, the job runs as soon as it is available again.
# Results are appended to backup-log.txt in the output directory.
#
# Remove with:  Unregister-ScheduledTask -TaskName "MeliosDira DB backup" -Confirm:$false

param(
    [Parameter(Mandatory = $true)][string]$OutputDir,
    [string]$Time = "12:00",
    [int]$KeepDays = 30,
    [string]$Python = "",
    [string]$TaskName = "MeliosDira DB backup"
)

$ErrorActionPreference = "Stop"
$script = Join-Path $PSScriptRoot "backup_databases.py"
if (-not (Test-Path $script)) { throw "backup_databases.py not found next to this script" }

if (-not $Python) {
    # pythonw runs without opening a console window.
    $python = (Get-Command python -ErrorAction Stop).Source
    $candidate = Join-Path (Split-Path $python) "pythonw.exe"
    $Python = if (Test-Path $candidate) { $candidate } else { $python }
}

New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..")

$action = New-ScheduledTaskAction `
    -Execute $Python `
    -Argument "`"$script`" --output-dir `"$OutputDir`" --keep-days $KeepDays" `
    -WorkingDirectory $repoRoot
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Description "Daily integrity-checked backup of the Melios Dira prediction databases" `
    -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null

Write-Output "Registered '$TaskName': daily at $Time -> $OutputDir (keep $KeepDays days) using $Python"
