@echo off
rem Avvia il server locale e apre le foto delle carte: http://127.0.0.1:8765/tools/foto.html
rem Se il server e' gia' aperto in un'altra finestra, apre solo la pagina.
rem Per fermarlo chiudi questa finestra (o Ctrl+C).
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
title Collezione Pokemon - server locale
where python >nul 2>nul || (echo Python non trovato: installalo o aggiungilo al PATH. & pause & exit /b 1)
python tools\server.py --apri=foto %*
pause
