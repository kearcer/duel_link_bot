@echo off
setlocal
cd /d "%~dp0"
if /i "%~1"=="--scheduled" set "AUTO_WORKFLOW_NO_PAUSE=1"

set "MUMU_MANAGER=C:\Program Files\Netease\MuMu Player 12\nx_main\MuMuManager.exe"
set "MUMU_INDEX=0"
set "XUNYOU_PACKAGE=cn.wsds.gamemaster"
set "GAME_PACKAGE=jp.konami.duellinks"
set "XUNYOU_HOME_WAIT_SECONDS=12"
set "WORK_DIR=%~dp0"
set "MUMU_WAIT_SECONDS=20"
set "GAME_WAIT_SECONDS=40"
set "TAP_TITLE_SCREEN=0"
set "DUEL_STAGE_DEVICE=127.0.0.1:16384"
set "TAP_X=540"
set "TAP_Y=960"

if exist "%~dp0auto_workflow_config.bat" (
    call "%~dp0auto_workflow_config.bat"
) else (
    echo Configuration not found. Copy auto_workflow_config.bat.example to auto_workflow_config.bat and set your paths.
)
if not defined TARGET_BAT set "TARGET_BAT=%WORK_DIR%run_duel_stage.bat"
for %%I in ("%MUMU_MANAGER%") do set "MUMU_DIR=%%~dpI"
if not defined ADB_EXE if exist "%MUMU_DIR%adb.exe" set "ADB_EXE=%MUMU_DIR%adb.exe"

if not exist "%MUMU_MANAGER%" goto missing_mumu
if not exist "%TARGET_BAT%" goto missing_launcher
if not defined ADB_EXE goto missing_adb
if not exist "%ADB_EXE%" goto missing_adb
if not defined DUEL_STAGE_DEVICE goto missing_device
if not defined XUNYOU_PACKAGE goto missing_xunyou

echo [1/4] Starting MuMu...
"%MUMU_MANAGER%" control --vmindex "%MUMU_INDEX%" launch
if errorlevel 1 goto failed_mumu_start
timeout /t %MUMU_WAIT_SECONDS% /nobreak >nul

echo [2/4] Connecting to MuMu ADB...
for /L %%I in (1,1,30) do (
    "%ADB_EXE%" connect "%DUEL_STAGE_DEVICE%" >nul 2>&1
    "%ADB_EXE%" -s "%DUEL_STAGE_DEVICE%" get-state 2>nul | findstr /x "device" >nul
    if not errorlevel 1 goto android_ready
    timeout /t 2 /nobreak >nul
)
set "AUTO_WORKFLOW_ERROR=MuMu ADB device did not become ready: %DUEL_STAGE_DEVICE%"
goto failed

:android_ready
echo [2/4] Starting Xunyou inside MuMu...
"%ADB_EXE%" -s "%DUEL_STAGE_DEVICE%" shell monkey -p "%XUNYOU_PACKAGE%" -c android.intent.category.LAUNCHER 1
if errorlevel 1 goto failed_xunyou_start
timeout /t %XUNYOU_HOME_WAIT_SECONDS% /nobreak >nul

echo [3/4] Opening Duel Links in Xunyou...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\ensure_xunyou_acceleration.ps1" -AdbExe "%ADB_EXE%" -Device "%DUEL_STAGE_DEVICE%" -Package "%XUNYOU_PACKAGE%"
if errorlevel 1 goto failed_acceleration
call :is_game_foreground
if not errorlevel 1 goto game_started
echo Xunyou did not open Duel Links. Starting the game through ADB...
"%ADB_EXE%" -s "%DUEL_STAGE_DEVICE%" shell monkey -p "%GAME_PACKAGE%" -c android.intent.category.LAUNCHER 1
if errorlevel 1 goto failed_game_start
for /L %%I in (1,1,20) do (
    call :is_game_foreground
    if not errorlevel 1 goto game_started
    timeout /t 2 /nobreak >nul
)
goto failed_game_start

:game_started
echo Waiting for Duel Links to load...
timeout /t %GAME_WAIT_SECONDS% /nobreak >nul

if "%TAP_TITLE_SCREEN%"=="1" (
    if not defined ADB_EXE (
        set "AUTO_WORKFLOW_ERROR=ADB executable is not configured."
        goto failed
    )
    if not exist "%ADB_EXE%" (
        set "AUTO_WORKFLOW_ERROR=ADB executable not found: %ADB_EXE%"
        goto failed
    )
    if defined DUEL_STAGE_DEVICE (
        "%ADB_EXE%" connect "%DUEL_STAGE_DEVICE%"
        if errorlevel 1 goto failed_adb
        "%ADB_EXE%" -s "%DUEL_STAGE_DEVICE%" shell input tap %TAP_X% %TAP_Y%
    ) else (
        "%ADB_EXE%" shell input tap %TAP_X% %TAP_Y%
    )
    if errorlevel 1 goto failed_adb
    timeout /t 10 /nobreak >nul
)

call :is_game_foreground
if errorlevel 1 goto failed_game_start
echo [4/4] Running Stage 0 without interactive prompts...
echo Launcher: "%TARGET_BAT%" 0
set "DUEL_STAGE_ADB=%ADB_EXE%"
set "DUEL_STAGE_ONCE=1"
set "DUEL_STAGE_NO_PAUSE=1"
call "%TARGET_BAT%" 0
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" goto failed_stage
echo Workflow completed successfully.
if not defined AUTO_WORKFLOW_NO_PAUSE pause
exit /b 0

:is_game_foreground
"%ADB_EXE%" -s "%DUEL_STAGE_DEVICE%" shell dumpsys activity activities | findstr "topResumedActivity mResumedActivity" | findstr /l /c:"%GAME_PACKAGE%/" >nul
exit /b %ERRORLEVEL%

:missing_mumu
set "AUTO_WORKFLOW_ERROR=MuMuManager executable not found: %MUMU_MANAGER%"
goto failed

:missing_xunyou
set "AUTO_WORKFLOW_ERROR=Xunyou Android package is not configured."
goto failed

:missing_adb
set "AUTO_WORKFLOW_ERROR=ADB executable not found or not configured: %ADB_EXE%"
goto failed

:missing_device
set "AUTO_WORKFLOW_ERROR=DUEL_STAGE_DEVICE is not configured."
goto failed

:missing_launcher
set "AUTO_WORKFLOW_ERROR=Duel stage launcher not found: %TARGET_BAT%"
goto failed

:failed_mumu_start
set "AUTO_WORKFLOW_ERROR=Failed to start MuMu."
goto failed

:failed_xunyou_start
set "AUTO_WORKFLOW_ERROR=Failed to start the Xunyou Android app package: %XUNYOU_PACKAGE%"
goto failed

:failed_game_start
set "AUTO_WORKFLOW_ERROR=Duel Links is not in the foreground: %GAME_PACKAGE%. Check installation, Xunyou acceleration and any dialogs in MuMu. Stage 0 was not started."
goto failed

:failed_acceleration
set "AUTO_WORKFLOW_ERROR=Xunyou acceleration could not be verified. Game launch and Stage 0 were blocked. See Xunyou diagnostics in %%LOCALAPPDATA%%\DuelLinkBot\logs."
goto failed

:failed_adb
set "AUTO_WORKFLOW_ERROR=ADB command failed."
goto failed

:failed_stage
set "AUTO_WORKFLOW_ERROR=Stage 0 returned exit code %RESULT%."

:failed
echo ERROR: %AUTO_WORKFLOW_ERROR%
if not defined AUTO_WORKFLOW_NO_PAUSE pause
exit /b 1
