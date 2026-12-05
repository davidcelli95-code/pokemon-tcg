@echo off
rem Avvia il modulo di inserimento carte: http://127.0.0.1:8765/tools/entry.html
rem Per fermarlo chiudi questa finestra (o Ctrl+C).
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
title Collezione Pokemon - inserimento carte
where python >nul 2>nul || (echo Python non trovato: installalo o aggiungilo al PATH. & pause & exit /b 1)
python tools\server.py %*
pause
