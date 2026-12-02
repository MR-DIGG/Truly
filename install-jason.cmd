@echo off
rem One-time setup. This is the only part of Jason that uses the internet (ADR-0009).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\install.ps1"
pause
