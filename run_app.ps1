# Run the Melios Dira app for normal use (plan Phase 8, S0).
#
#   pwsh ./run_app.ps1            # normal run: no auto-reload
#   pwsh ./run_app.ps1 -Dev       # development: reload on file changes
#
# Normal runs do not use --reload: with it, the server loads code while files
# are half-edited (this put an unfinished model switch live during P6.5).
# The server listens on 127.0.0.1 only; public access goes through a tunnel
# (plan X3), never by exposing this port.

param(
    [switch]$Dev,
    [int]$Port = 8000,
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "v4_web")

$uvicornArgs = @("-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "$Port",
                 "--proxy-headers", "--forwarded-allow-ips", "127.0.0.1")
if ($Dev) {
    $uvicornArgs += "--reload"
    Write-Output "Development mode (auto-reload) on http://127.0.0.1:$Port"
} else {
    Write-Output "Running on http://127.0.0.1:$Port (no auto-reload; restart to load code changes)"
}
& $Python @uvicornArgs
