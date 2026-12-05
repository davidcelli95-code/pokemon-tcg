@echo off
rem Caricamento in blocco: trascina un file CSV o Excel su questo file.
rem Prima simula, poi chiede conferma prima di scrivere in data.json.
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
title Collezione Pokemon - caricamento bulk
where python >nul 2>nul || (echo Python non trovato: installalo o aggiungilo al PATH. & pause & exit /b 1)
if "%~1"=="" (
  echo Trascina un file CSV o Excel sopra carica_bulk.cmd.
  echo Il modello vuoto e' tools\bulk_modello.csv
  pause & exit /b 1
)
echo === Simulazione: non scrive niente ===
python tools\bulk.py "%~1" --prova
if errorlevel 1 (pause & exit /b 1)
echo.
choice /c SN /m "Aggiungo davvero queste carte alla collezione"
if errorlevel 2 (echo Annullato, nessuna modifica. & pause & exit /b 0)
python tools\bulk.py "%~1"
pause
