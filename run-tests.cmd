@echo off
cd /d "%~dp0"
"%~dp0runtime\python\python.exe" -m unittest discover -s tests -v
pause
