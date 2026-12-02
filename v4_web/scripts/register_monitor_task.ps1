# Register (or update) a daily Windows Task Scheduler job that checks the
# promoted live models against their rollback criteria (monitor_promotions.py).
#
#   pwsh v4_web/scripts/register_monitor_task.ps1
#
# Runs as the current user (no admin needed), daily at -Time. If the laptop is
# asleep or off at that time, the job runs as soon as it is available again.
# Reports are written to <Documents>\MeliosDira-backups\monitoring\.
#
# Remove with:  Unregister-ScheduledTask -TaskName "MeliosDira promotion monitor" -Confirm:$false

param(
    [string]$Time = "12:30",
    [string]$Python = "",
    [string]$TaskName = "MeliosDira promotion monitor"
)

$ErrorActionPreference = "Stop"
$script = Join-Path $PSScriptRoot "monitor_promotions.py"
if (-not (Test-Path $script)) { throw "monitor_promotions.py not found next to this script" }

if (-not $Python) {
    $python = (Get-Command python -ErrorAction Stop).Source
    $candidate = Join-Path (Split-Path $python) "pythonw.exe"
    $Python = if (Test-Path $candidate) { $candidate } else { $python }
}

$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$action = New-ScheduledTaskAction -Execute $Python -Argument "`"$script`"" -WorkingDirectory $repoRoot
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 15)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Description "Daily rollback-criteria check for the promoted Melios Dira live models" `
    -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null

Write-Output "Registered '$TaskName': daily at $Time using $Python"
