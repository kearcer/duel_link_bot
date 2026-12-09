[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$AdbExe,
    [Parameter(Mandatory = $true)][string]$Device,
    [string]$Package = 'cn.wsds.gamemaster'
)

$ErrorActionPreference = 'Stop'
$gameName = [System.Net.WebUtility]::HtmlDecode('&#28216;&#25103;&#29579;')
$successText = [System.Net.WebUtility]::HtmlDecode('&#21152;&#36895;&#25104;&#21151;')
$accelText = [System.Net.WebUtility]::HtmlDecode('&#21152;&#36895;')

function Invoke-Adb([string[]]$Arguments) {
    $ErrorActionPreference = 'Continue'
    $output = & $AdbExe -s $Device @Arguments 2>&1
    if ($LASTEXITCODE -ne 0) { throw "ADB failed: $($output -join ' ')" }
    return ($output -join "`n")
}

function Get-XunyouUi {
    # Remove old output: uiautomator can report idle errors with exit code zero.
    Invoke-Adb @('shell', 'rm', '-f', $remoteXml) | Out-Null
    $message = Invoke-Adb @('shell', 'uiautomator', 'dump', '--compressed', $remoteXml)
    if ($message -match 'ERROR: could not get idle state\.') {
        Write-Warning 'Xunyou UI is continuously updating; reading a non-idle snapshot.'
        Invoke-Adb @('shell', 'rm', '-f', $remoteXml) | Out-Null
        $helper = Join-Path $PSScriptRoot 'xunyou-ui-dump.jar'
        if (-not (Test-Path -LiteralPath $helper)) { throw "Missing UI snapshot helper: $helper" }
        Invoke-Adb @('push', $helper, $remoteJar) | Out-Null
        $message = Invoke-Adb @('shell', "CLASSPATH=${remoteJar}:/system/framework/uiautomator.jar", 'app_process', '/system/bin', 'XunyouUiDump', $remoteXml)
        if ($message -notmatch '(?m)^DUEL_UI_SNAPSHOT_OK\r?$') { throw "UI snapshot failed: $message" }
    }
    elseif ($message -notmatch 'UI hierchary dumped to:') { throw "UI dump failed: $message" }
    [xml]$ui = Invoke-Adb @('shell', 'cat', $remoteXml)
    return $ui
}

function Find-Control($Ui, [string]$Id) {
    return @($Ui.SelectNodes('.//node') | Where-Object {
        $_.'resource-id' -eq "${Package}:id/$Id" -and $_.enabled -eq 'true'
    })
}

function Test-Acceleration($Ui) {
    $titles = @(Find-Control $Ui 'tv_game_name_in_title')
    $status = @(Find-Control $Ui 'tv_accel_progress_title')
    return ($titles.Count -eq 1 -and $titles[0].text.Contains($gameName) -and
        $status.Count -eq 1 -and $status[0].text -eq $successText -and
        @(Find-Control $Ui 'tv_stop_acc').Count -eq 1)
}

function Tap-Control($Node) {
    if ($Node.bounds -notmatch '^\[(\d+),(\d+)\]\[(\d+),(\d+)\]$') {
        throw 'Invalid UI control bounds.'
    }
    $x = [int](([int]$Matches[1] + [int]$Matches[3]) / 2)
    $y = [int](([int]$Matches[2] + [int]$Matches[4]) / 2)
    Invoke-Adb @('shell', 'input', 'tap', "$x", "$y") | Out-Null
}

function Ensure-Acceleration {
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        Write-Host "Xunyou acceleration verification attempt $attempt/3"
        Invoke-Adb @('shell', 'monkey', '-p', $Package, '-c', 'android.intent.category.LAUNCHER', '1') | Out-Null
        Start-Sleep -Seconds 3
        for ($step = 0; $step -lt 6; $step++) {
            try { $ui = Get-XunyouUi }
            catch {
                Write-Warning $_.Exception.Message
                Start-Sleep -Seconds 2
                continue
            }
            if (Test-Acceleration $ui) {
                Write-Host 'Duel Links acceleration success confirmed by Xunyou UI.'
                return
            }
            # Only dismiss the known recommendation close control, never arbitrary ads.
            $close = @(Find-Control $ui 'iv_close_icon')
            if ($close.Count -eq 1) {
                Tap-Control $close[0]
            }
            else {
                $title = @(Find-Control $ui 'tv_game_name_in_title')
                if ($title.Count -eq 1 -and $title[0].text.Contains($gameName)) {
                    $buttons = @(Find-Control $ui 'layout_accel_button' | Where-Object {
                        $_.clickable -eq 'true' -and
                        @(Find-Control $_ 'tv_accel_button' | Where-Object { $_.text -eq $accelText }).Count -eq 1
                    })
                    if ($buttons.Count -eq 1) {
                        Write-Host 'Tapping Duel Links acceleration button.'
                        Tap-Control $buttons[0]
                    }
                    else {
                        Write-Host 'Waiting for a recognized acceleration control or success state.'
                    }
                }
                else {
                    $games = @(Find-Control $ui 'tv_game_name' | Where-Object { $_.text.Contains($gameName) })
                    if ($games.Count -eq 1) {
                        $row = $games[0].ParentNode
                        $buttons = @()
                        while ($row -and $row.Name -eq 'node') {
                            $buttons = @(Find-Control $row 'tv_game_start_accel')
                            if ($buttons.Count -gt 0) { break }
                            $row = $row.ParentNode
                        }
                        if ($buttons.Count -eq 1) { Tap-Control $buttons[0] }
                        else { Tap-Control $games[0] }
                    }
                }
            }
            Start-Sleep -Seconds 3
        }
    }
    throw 'Xunyou acceleration was not confirmed after 3 attempts. Game and Stage 0 will not be started.'
}

if ($MyInvocation.InvocationName -ne '.') {
    $remoteXml = "/sdcard/duel-xunyou-$PID.xml"
    $remoteJar = "/data/local/tmp/duel-xunyou-$PID.jar"
    try {
        Ensure-Acceleration
    }
    catch {
        Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
        $logDir = Join-Path $env:LOCALAPPDATA 'DuelLinkBot\logs'
        New-Item -ItemType Directory -Path $logDir -Force | Out-Null
        $diagnostic = Join-Path $logDir ("xunyou-failed-{0}-{1}" -f (Get-Date -Format 'yyyyMMdd-HHmmss'), $PID)
        try {
            Invoke-Adb @('shell', 'screencap', '-p', "$remoteXml.png") | Out-Null
            Invoke-Adb @('pull', "$remoteXml.png", "$diagnostic.png") | Out-Null
            Write-Host "Failure screenshot: $diagnostic.png"
        }
        catch { Write-Warning "Failed to capture diagnostics: $($_.Exception.Message)" }
        exit 1
    }
    finally {
        try { Invoke-Adb @('shell', 'rm', '-f', $remoteXml, "$remoteXml.png", $remoteJar) | Out-Null }
        catch { Write-Warning "Failed to clean Android diagnostics: $($_.Exception.Message)" }
    }
}
