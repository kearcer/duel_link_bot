@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0duel_stages.exe" (
    start "" "%~dp0duel_stages.exe" --gui %*
    exit /b 0
)
where pyw >nul 2>nul
if not errorlevel 1 (
    start "" pyw -3 "%~dp0duel_stages_gui.py" %*
    exit /b 0
)
where pythonw >nul 2>nul
if not errorlevel 1 (
    start "" pythonw "%~dp0duel_stages_gui.py" %*
    exit /b 0
)
python "%~dp0duel_stages_gui.py" %*
exit /b %ERRORLEVEL%
