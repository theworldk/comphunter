@echo off
rem comphunter MCP server launcher (stdio). Configure in any MCP client (e.g. Cursor).
setlocal
set "BASE=%~dp0.."
pushd "%BASE%"
py -m comphunter.mcp_server %*
set "RC=%ERRORLEVEL%"
popd
exit /b %RC%
