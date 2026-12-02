@echo off
rem Clean stop: the core sees data\STOP, logs its shutdown, and exits. Then the dashboard closes.
cd /d "%~dp0"
if not exist data mkdir data
type nul > data\STOP
timeout /t 2 /nobreak >nul
taskkill /FI "WINDOWTITLE eq Jason observe*" >nul 2>&1
echo Jason stopped.
