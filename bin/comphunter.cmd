@echo off
rem comphunter CLI launcher (Windows). Requires the Python 3 "py" launcher.
setlocal
set "BASE=%~dp0.."
pushd "%BASE%"
py -m comphunter %*
set "RC=%ERRORLEVEL%"
popd
exit /b %RC%
