@echo off
rem Measures Jason's brain on this PC (ADR-0010). Stop Jason first.
cd /d "%~dp0"
set PYTHONUTF8=1
"%~dp0runtime\python\python.exe" "%~dp0tools\benchmark.py" %*
pause
