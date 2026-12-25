@echo off
setlocal
cd /d "%~dp0"
if /i "%~1"=="--scheduled" set "AUTO_WORKFLOW_NO_PAUSE=1"

set "MUMU_MANAGER=C:\Program Files\Netease\MuMu Player 12\nx_main\MuMuManager.exe"
set "MUMU_INDEX=0"
set "UU_PACKAGE=com.netease.uu"
set "MCLASH_PACKAGE=com.github.metacubex.clash.meta"
set "GAME_PACKAGE=jp.konami.duellinks"
set "UU_HOME_WAIT_SECONDS=8"
set "MCLASH_HOME_WAIT_SECONDS=6"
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

powershell.exe -NoProfile -Command "$m = $null; if ([System.Threading.Mutex]::TryOpenExisting('Local\DuelLinkBot_StageRunner', [ref]$m)) { $m.Dispose(); exit 42 }" >nul 2>&1
if "%ERRORLEVEL%"=="42" goto already_running

echo [1/4] Starting MuMu...
powershell.exe -NoProfile -Command "$nx = Get-Process -Name 'MuMuNxMain' -ErrorAction SilentlyContinue; $hl = Get-Process -Name 'MuMuVMMHeadless' -ErrorAction SilentlyContinue; if (-not $nx -and $hl) { $hl | Stop-Process -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2 }; if (-not (Get-Process -Name 'MuMuNxMain' -ErrorAction SilentlyContinue)) { $nxExe = '%MUMU_DIR%MuMuNxMain.exe'; if (Test-Path -LiteralPath $nxExe) { Start-Process -FilePath $nxExe; Start-Sleep -Seconds 4 } }" >nul 2>&1
"%MUMU_MANAGER%" control --vmindex "%MUMU_INDEX%" launch
if errorlevel 1 goto failed_mumu_start

echo [2/4] Connecting to MuMu ADB...
set "MUMU_ADB_FILE=%TEMP%\duel_link_mumu_adb_%RANDOM%.txt"
set "RESOLVED_DEVICE="
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\resolve_mumu_adb.ps1" -AdbExe "%ADB_EXE%" -MuMuManager "%MUMU_MANAGER%" -VmIndex "%MUMU_INDEX%" -DefaultDevice "%DUEL_STAGE_DEVICE%" -OutFile "%MUMU_ADB_FILE%" >nul 2>&1
if exist "%MUMU_ADB_FILE%" (
    set /p RESOLVED_DEVICE=<"%MUMU_ADB_FILE%"
    del /q "%MUMU_ADB_FILE%" >nul 2>&1
)
if defined RESOLVED_DEVICE goto device_resolved
call :sleep_seconds %MUMU_WAIT_SECONDS%
for /L %%I in (1,1,30) do (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\resolve_mumu_adb.ps1" -AdbExe "%ADB_EXE%" -MuMuManager "%MUMU_MANAGER%" -VmIndex "%MUMU_INDEX%" -DefaultDevice "%DUEL_STAGE_DEVICE%" -OutFile "%MUMU_ADB_FILE%" >nul 2>&1
    if exist "%MUMU_ADB_FILE%" (
        set /p RESOLVED_DEVICE=<"%MUMU_ADB_FILE%"
        del /q "%MUMU_ADB_FILE%" >nul 2>&1
    )
    if defined RESOLVED_DEVICE goto device_resolved
    call :sleep_seconds 2
)
set "AUTO_WORKFLOW_ERROR=MuMu ADB device did not become ready: %DUEL_STAGE_DEVICE%"
goto failed

:device_resolved
set "DUEL_STAGE_DEVICE=%RESOLVED_DEVICE%"
echo Target ADB device: %DUEL_STAGE_DEVICE%

:android_ready
set "HAS_UU=0"
if defined UU_PACKAGE (
    "%ADB_EXE%" -s "%DUEL_STAGE_DEVICE%" shell pm path "%UU_PACKAGE%" 2>nul | findstr /b /c:"package:" >nul
    if not errorlevel 1 set "HAS_UU=1"
)
if "%HAS_UU%"=="1" goto use_uu

echo [2/4] UU Accelerator is not installed; falling back to Mclash inside MuMu...
if not defined MCLASH_PACKAGE goto missing_mclash
"%ADB_EXE%" -s "%DUEL_STAGE_DEVICE%" shell monkey -p "%MCLASH_PACKAGE%" -c android.intent.category.LAUNCHER 1
if errorlevel 1 goto failed_mclash_start
call :sleep_seconds %MCLASH_HOME_WAIT_SECONDS%

echo [3/4] Enabling Mclash proxy service and starting Duel Links...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\ensure_mclash_proxy.ps1" -AdbExe "%ADB_EXE%" -Device "%DUEL_STAGE_DEVICE%" -Package "%MCLASH_PACKAGE%"
if errorlevel 1 goto failed_proxy
call :is_game_foreground
if not errorlevel 1 goto game_started
echo Starting Duel Links through ADB...
"%ADB_EXE%" -s "%DUEL_STAGE_DEVICE%" shell monkey -p "%GAME_PACKAGE%" -c android.intent.category.LAUNCHER 1
if errorlevel 1 goto failed_game_start
for /L %%I in (1,1,20) do (
    call :is_game_foreground
    if not errorlevel 1 goto game_started
    call :sleep_seconds 2
)
goto failed_game_start

:use_uu
echo [2/4] Starting UU Accelerator inside MuMu...
"%ADB_EXE%" -s "%DUEL_STAGE_DEVICE%" shell monkey -p "%UU_PACKAGE%" -c android.intent.category.LAUNCHER 1
if errorlevel 1 goto failed_uu_start
call :sleep_seconds %UU_HOME_WAIT_SECONDS%

echo [3/4] Accelerating and opening Duel Links inside UU Accelerator...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\ensure_uu_acceleration.ps1" -AdbExe "%ADB_EXE%" -Device "%DUEL_STAGE_DEVICE%" -Package "%UU_PACKAGE%" -GamePackage "%GAME_PACKAGE%"
if errorlevel 1 goto failed_uu_acceleration
for /L %%I in (1,1,10) do (
    call :is_game_foreground
    if not errorlevel 1 goto game_started
    call :sleep_seconds 2
)
goto failed_game_start

:game_started
echo Waiting for Duel Links to load...
call :sleep_seconds %GAME_WAIT_SECONDS%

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
    call :sleep_seconds 10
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

:sleep_seconds
set /a _WAIT_SECS=%~1
if %_WAIT_SECS% LEQ 0 exit /b 0
powershell.exe -NoProfile -Command "Start-Sleep -Seconds %_WAIT_SECS%" >nul 2>&1
exit /b 0

:is_game_foreground
"%ADB_EXE%" -s "%DUEL_STAGE_DEVICE%" shell dumpsys window | findstr "mCurrentFocus" | findstr /l /c:"%GAME_PACKAGE%/" >nul
exit /b %ERRORLEVEL%

:missing_mumu
set "AUTO_WORKFLOW_ERROR=MuMuManager executable not found: %MUMU_MANAGER%"
goto failed

:missing_mclash
set "AUTO_WORKFLOW_ERROR=Mclash Android package is not configured."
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

:failed_uu_start
set "AUTO_WORKFLOW_ERROR=Failed to start the UU Accelerator Android app package: %UU_PACKAGE%"
goto failed

:failed_uu_acceleration
set "AUTO_WORKFLOW_ERROR=UU Accelerator could not be verified or failed to launch Duel Links. Stage 0 was not started. See UU diagnostics in %%LOCALAPPDATA%%\DuelLinkBot\logs."
goto failed

:failed_mclash_start
set "AUTO_WORKFLOW_ERROR=Failed to start the Mclash Android app package: %MCLASH_PACKAGE%"
goto failed

:failed_game_start
set "AUTO_WORKFLOW_ERROR=Duel Links is not in the foreground: %GAME_PACKAGE%. Check installation, UU Accelerator or Mclash proxy service, and any dialogs in MuMu. Stage 0 was not started."
goto failed

:failed_proxy
set "AUTO_WORKFLOW_ERROR=Mclash proxy service could not be verified. Game launch and Stage 0 were blocked. See Mclash diagnostics in %%LOCALAPPDATA%%\DuelLinkBot\logs."
goto failed

:failed_adb
set "AUTO_WORKFLOW_ERROR=ADB command failed."
goto failed

:failed_stage
set "AUTO_WORKFLOW_ERROR=Stage 0 returned exit code %RESULT%."
goto failed

:already_running
set "AUTO_WORKFLOW_ERROR=Another DuelLinkBot instance is already running. Skipping duplicate launch."

:failed
echo ERROR: %AUTO_WORKFLOW_ERROR%
if not defined AUTO_WORKFLOW_NO_PAUSE pause
exit /b 1
