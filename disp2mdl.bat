@echo off
rem Double-click to start, or drop a .bsp on this file to open it straight away.
cd /d "%~dp0"
python -m disp2mdl %*
if errorlevel 1 pause
