# comphunter MCP server launcher (PowerShell, stdio transport).
$ErrorActionPreference = "Stop"
$base = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Push-Location $base
try {
    py -m comphunter.mcp_server @args
} finally {
    Pop-Location
}
exit $LASTEXITCODE
