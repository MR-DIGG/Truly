@echo off
setlocal
title Jason core
cd /d "%~dp0"
set "PY=%~dp0runtime\python\python.exe"
if not exist "%PY%" (
  echo Jason isn't installed yet. Run install-jason.cmd first ^(one-time, about 11 MB^).
  pause
  exit /b 1
)
set PYTHONUTF8=1
set PYTHONDONTWRITEBYTECODE=1
rem Observability backend + dashboard in its own window, so the window stays open if the brain crashes (L6).
start "Jason observe" /min "%PY%" -m jason_observe --open
rem The core (L0-L5, L7). Ctrl+C here, stop-jason.cmd, or kill-jason.cmd stops it.
"%PY%" -m jason
endlocal
