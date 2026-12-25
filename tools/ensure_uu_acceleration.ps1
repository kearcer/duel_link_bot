[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$AdbExe,
    [Parameter(Mandatory = $true)][string]$Device,
    [string]$Package = 'com.netease.uu',
    [string]$GamePackage = 'jp.konami.duellinks'
)

$ErrorActionPreference = 'Stop'
$gameName = [System.Net.WebUtility]::HtmlDecode('&#28216;&#25103;&#29579;')
$boostText = [System.Net.WebUtility]::HtmlDecode('&#21152;&#36895;')
$oneClickBoostText = [System.Net.WebUtility]::HtmlDecode('&#19968;&#38190;&#21152;&#36895;')
$resumeBoostText = [System.Net.WebUtility]::HtmlDecode('&#32487;&#32493;&#21152;&#36895;')
$boostingText = [System.Net.WebUtility]::HtmlDecode('&#27491;&#22312;&#21152;&#36895;')
$openGameText = [System.Net.WebUtility]::HtmlDecode('&#25171;&#24320;&#28216;&#25103;')
$localGamesText = [System.Net.WebUtility]::HtmlDecode('&#26412;&#22320;&#28216;&#25103;')

function Invoke-Adb([string[]]$Arguments) {
    $ErrorActionPreference = 'Continue'
    $output = & $AdbExe -s $Device @Arguments 2>&1
    if ($LASTEXITCODE -ne 0) { throw "ADB failed: $($output -join ' ')" }
    return ($output -join "`n")
}

function Get-AndroidUi {
    # Remove old output: uiautomator can report idle errors with exit code zero.
    Invoke-Adb @('shell', 'rm', '-f', $remoteXml) | Out-Null
    $message = Invoke-Adb @('shell', 'uiautomator', 'dump', '--compressed', $remoteXml)
    if ($message -match 'ERROR: could not get idle state\.') {
        Write-Warning 'Android UI is continuously updating; reading a non-idle snapshot.'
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

function Find-Control($Root, [string]$Id) {
    return @($Root.SelectNodes('.//node') | Where-Object {
        $_.'resource-id' -eq "${Package}:id/$Id" -and $_.enabled -eq 'true'
    })
}

function Tap-Control($Node) {
    if ($Node.bounds -notmatch '^\[(\d+),(\d+)\]\[(\d+),(\d+)\]$') {
        throw 'Invalid UI control bounds.'
    }
    $x = [int](([int]$Matches[1] + [int]$Matches[3]) / 2)
    $y = [int](([int]$Matches[2] + [int]$Matches[4]) / 2)
    Invoke-Adb @('shell', 'input', 'tap', "$x", "$y") | Out-Null
}

function Test-UuVpnConnected {
    param([string]$ConnectivityDump)
    if ([string]::IsNullOrWhiteSpace($ConnectivityDump)) { return $false }
    foreach ($line in ($ConnectivityDump -split "`r?`n")) {
        if ($line -match 'VPN CONNECTED' -and ($line -match 'sessionId=UU' -or $line -match 'InterfaceName:\s*tun\d+')) {
            return $true
        }
    }
    return $false
}

function Test-UuServiceDump {
    param(
        [string]$ServicesDump,
        [string]$ConnectivityDump = ''
    )
    if ([string]::IsNullOrWhiteSpace($ServicesDump)) { return $false }

    $servicePattern = [regex]::Escape("${Package}/.vpn.UUVpnService") + '\d*'
    $records = $ServicesDump -split '(?m)(?=^\s*\*\s+ServiceRecord\{)'
    foreach ($record in $records) {
        if ($record -match $servicePattern -and $record -match 'isForeground=true' -and $record -match 'startRequested=true') {
            if ([string]::IsNullOrWhiteSpace($ConnectivityDump) -or (Test-UuVpnConnected -ConnectivityDump $ConnectivityDump)) {
                return $true
            }
        }
    }
    return $false
}

function Test-UuAccelerationRunning {
    $servicesDump = Invoke-Adb @('shell', 'dumpsys', 'activity', 'services', $Package)
    if ([string]::IsNullOrWhiteSpace($servicesDump)) { return $false }
    $connectivityDump = Invoke-Adb @('shell', 'dumpsys', 'connectivity')
    return (Test-UuServiceDump -ServicesDump $servicesDump -ConnectivityDump $connectivityDump)
}

function Test-GameForeground {
    $gamePattern = [regex]::Escape("${GamePackage}/")
    $windowDump = Invoke-Adb @('shell', 'dumpsys', 'window')
    if ($windowDump -match "mCurrentFocus=Window\{[^\}]*\b$gamePattern") {
        return $true
    }
    $activityDump = Invoke-Adb @('shell', 'dumpsys', 'activity', 'activities')
    return ($activityDump -match "(?m)^\s*ResumedActivity:.*$gamePattern")
}

function Confirm-VpnDialogIfPresent($Ui) {
    $okButtons = @($Ui.SelectNodes('.//node') | Where-Object {
        $_.package -eq 'com.android.vpndialogs' -and
        $_.'resource-id' -eq 'android:id/button1' -and
        $_.enabled -eq 'true'
    })
    if ($okButtons.Count -eq 1) {
        Write-Host 'Confirming Android VPN permission dialog.'
        Tap-Control $okButtons[0]
        return $true
    }
    return $false
}

function Test-UuLoginScreen($Ui) {
    return (@(Find-Control $Ui 'cl_login_rect').Count -gt 0 -or @(Find-Control $Ui 'phone_edit').Count -gt 0)
}

function Find-UuPopupCloseButton($Ui) {
    if (@(Find-Control $Ui 'boost3_root').Count -gt 0 -or @(Find-Control $Ui 'pager').Count -gt 0) {
        return $null
    }
    foreach ($closeId in @('close', 'iv_close', 'iv_close_icon')) {
        $buttons = @(Find-Control $Ui $closeId | Where-Object { $_.clickable -eq 'true' })
        if ($buttons.Count -eq 1) {
            return $buttons[0]
        }
    }
    return $null
}

function Find-UuDetailOpenGameButton($Ui) {
    $titles = @(Find-Control $Ui 'game_name_small' | Where-Object { $_.text -and $_.text.Contains($gameName) })
    if ($titles.Count -ne 1) { return $null }
    $openButtons = @(Find-Control $Ui 'boost3_open_game' | Where-Object {
        $_.clickable -eq 'true' -and ($_.text -eq $openGameText -or [string]::IsNullOrWhiteSpace($_.text))
    })
    if ($openButtons.Count -eq 1) {
        return $openButtons[0]
    }
    return $null
}

function Find-UuDetailBackButton($Ui) {
    if (@(Find-Control $Ui 'boost3_root').Count -eq 0) { return $null }
    $backButtons = @(Find-Control $Ui 'boost3_back' | Where-Object { $_.clickable -eq 'true' })
    if ($backButtons.Count -eq 1) {
        return $backButtons[0]
    }
    return $null
}

function Find-UuHomeGameAction($Ui) {
    $rows = @(Find-Control $Ui 'cl_boost_game')
    if ($rows.Count -eq 0) {
        $rows = @($Ui.SelectNodes('.//node') | Where-Object {
            $_.'resource-id' -eq "${Package}:id/action_container"
        })
    }
    foreach ($row in $rows) {
        $titles = @(Find-Control $row 'title' | Where-Object { $_.text -and $_.text.Contains($gameName) })
        if ($titles.Count -eq 0) { continue }

        $boostButtons = @(Find-Control $row 'button' | Where-Object {
            $_.clickable -eq 'true' -and
            @(Find-Control $_ 'button_title' | Where-Object {
                $_.text -eq $boostText -or $_.text -eq $oneClickBoostText -or $_.text -eq $resumeBoostText
            }).Count -gt 0
        })
        if ($boostButtons.Count -ge 1) {
            return [PSCustomObject]@{ Action = 'boost'; Node = $boostButtons[0] }
        }

        $clickableTitles = @($titles | Where-Object { $_.clickable -eq 'true' })
        if ($clickableTitles.Count -ge 1) {
            return [PSCustomObject]@{ Action = 'open_detail'; Node = $clickableTitles[0] }
        }

        $timeNodes = @(Find-Control $row 'time' | Where-Object { $_.clickable -eq 'true' })
        if ($timeNodes.Count -ge 1) {
            return [PSCustomObject]@{ Action = 'open_detail'; Node = $timeNodes[0] }
        }

        $subTitles = @(Find-Control $row 'sub_title' | Where-Object { $_.text -and $_.text.Contains($boostingText) })
        if ($subTitles.Count -ge 1) {
            return [PSCustomObject]@{ Action = 'open_detail'; Node = $titles[0] }
        }
    }
    return $null
}

function Find-UuBoostTab($Ui) {
    $boostTabs = @(Find-Control $Ui 'boost' | Where-Object { $_.clickable -eq 'true' -and $_.selected -ne 'true' })
    if ($boostTabs.Count -eq 1) {
        return $boostTabs[0]
    }
    $localTabTitles = @(Find-Control $Ui 'title' | Where-Object { $_.text -eq $localGamesText -and $_.selected -ne 'true' })
    foreach ($title in $localTabTitles) {
        $parent = $title.ParentNode
        if ($parent -and $parent.Name -eq 'node' -and $parent.clickable -eq 'true' -and $parent.enabled -eq 'true') {
            return $parent
        }
    }
    return $null
}

function Wait-UuAccelerationAndGame([int]$Checks = 5, [int]$DelaySeconds = 2) {
    for ($i = 0; $i -lt $Checks; $i++) {
        if ((Test-UuAccelerationRunning) -and (Test-GameForeground)) {
            return $true
        }
        Start-Sleep -Seconds $DelaySeconds
    }
    return ((Test-UuAccelerationRunning) -and (Test-GameForeground))
}

function Wait-UuVpnRunning([int]$Checks = 4, [int]$DelaySeconds = 2) {
    for ($i = 0; $i -lt $Checks; $i++) {
        if (Test-UuAccelerationRunning) { return $true }
        Start-Sleep -Seconds $DelaySeconds
    }
    return (Test-UuAccelerationRunning)
}

function Ensure-UuAcceleration {
    if ((Test-UuAccelerationRunning) -and (Test-GameForeground)) {
        Write-Host 'UU acceleration and Duel Links foreground already confirmed.'
        return
    }

    for ($attempt = 1; $attempt -le 3; $attempt++) {
        Write-Host "UU acceleration and game launch attempt $attempt/3"
        if ($attempt -gt 1) {
            Invoke-Adb @('shell', 'monkey', '-p', $Package, '-c', 'android.intent.category.LAUNCHER', '1') | Out-Null
            Start-Sleep -Seconds 3
        }

        for ($step = 0; $step -lt 8; $step++) {
            if ((Test-UuAccelerationRunning) -and (Test-GameForeground)) {
                Write-Host 'Duel Links acceleration and launch confirmed via UU.'
                return
            }

            try { $ui = Get-AndroidUi }
            catch {
                Write-Warning $_.Exception.Message
                Start-Sleep -Seconds 2
                continue
            }

            if (Test-UuLoginScreen $ui) {
                throw 'UU Accelerator is not logged in. Please log in to UU inside MuMu first.'
            }

            if (Confirm-VpnDialogIfPresent $ui) {
                Start-Sleep -Seconds 2
                continue
            }

            $popupClose = Find-UuPopupCloseButton $ui
            if ($null -ne $popupClose) {
                Write-Host 'Dismissing UU popup dialog.'
                Tap-Control $popupClose
                Start-Sleep -Seconds 2
                continue
            }

            $openGameButton = Find-UuDetailOpenGameButton $ui
            if ($null -ne $openGameButton) {
                if (Wait-UuVpnRunning -Checks 4 -DelaySeconds 1) {
                    Write-Host 'Tapping UU Open Game button to launch Duel Links.'
                    Tap-Control $openGameButton
                    if (Wait-UuAccelerationAndGame -Checks 6 -DelaySeconds 2) {
                        Write-Host 'Duel Links acceleration and launch confirmed via UU.'
                        return
                    }
                    continue
                }
            }

            $homeAction = Find-UuHomeGameAction $ui
            if ($null -ne $homeAction) {
                if ($homeAction.Action -eq 'boost') {
                    Write-Host 'Tapping UU boost button for Duel Links.'
                    Tap-Control $homeAction.Node
                    Start-Sleep -Seconds 3
                    if (Wait-UuAccelerationAndGame -Checks 4 -DelaySeconds 2) {
                        Write-Host 'Duel Links acceleration and auto-launch confirmed via UU.'
                        return
                    }
                }
                else {
                    Write-Host 'Opening Duel Links acceleration detail screen in UU.'
                    Tap-Control $homeAction.Node
                    Start-Sleep -Seconds 2
                }
                continue
            }

            $backButton = Find-UuDetailBackButton $ui
            if ($null -ne $backButton) {
                Write-Host 'Returning from UU detail screen to local games list.'
                Tap-Control $backButton
                Start-Sleep -Seconds 2
                continue
            }

            $boostTab = Find-UuBoostTab $ui
            if ($null -ne $boostTab) {
                Write-Host 'Switching to UU boost/local games tab.'
                Tap-Control $boostTab
                Start-Sleep -Seconds 2
                continue
            }

            if ($step -eq 2 -and @(Find-Control $ui 'recycler_view').Count -gt 0) {
                Write-Host 'Scrolling UU games list to locate Duel Links.'
                Invoke-Adb @('shell', 'input', 'swipe', '640', '520', '640', '220', '300') | Out-Null
                Start-Sleep -Seconds 2
                continue
            }

            Start-Sleep -Seconds 2
        }
    }

    throw 'UU acceleration or game launch was not confirmed after 3 attempts. Game and Stage 0 will not be started.'
}

if ($MyInvocation.InvocationName -ne '.') {
    $remoteXml = "/sdcard/duel-uu-$PID.xml"
    $remoteJar = "/data/local/tmp/duel-uu-$PID.jar"
    try {
        Ensure-UuAcceleration
    }
    catch {
        Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
        $logDir = Join-Path $env:LOCALAPPDATA 'DuelLinkBot\logs'
        New-Item -ItemType Directory -Path $logDir -Force | Out-Null
        $diagnostic = Join-Path $logDir ("uu-failed-{0}-{1}" -f (Get-Date -Format 'yyyyMMdd-HHmmss'), $PID)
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
