@echo off
rem Emergency stop (L7 kill switch, sentinel trigger). Halts the brain immediately and records it in the trace.
cd /d "%~dp0"
if not exist data mkdir data
type nul > data\KILL
echo Kill switch triggered. The dashboard stays open so you can see what was happening.
