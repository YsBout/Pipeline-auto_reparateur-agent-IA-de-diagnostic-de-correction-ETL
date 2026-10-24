@echo off
rem Windows : double-cliquer, ou lancer depuis une invite de commandes.
rem Voir docs\INSTALLATION.md, section Windows.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\autorepair.ps1" install %*
if errorlevel 1 (
  echo.
  echo Echec : lisez le message ci-dessus, puis relancez.
)
pause
