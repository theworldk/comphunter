# comphunter CLI launcher (PowerShell). Requires the Python 3 "py" launcher.
$ErrorActionPreference = "Stop"
$base = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Push-Location $base
try {
    py -m comphunter @args
} finally {
    Pop-Location
}
exit $LASTEXITCODE
