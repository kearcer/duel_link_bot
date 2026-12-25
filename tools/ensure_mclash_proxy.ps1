[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$AdbExe,
    [Parameter(Mandatory = $true)][string]$Device,
    [string]$Package = 'com.github.metacubex.clash.meta'
)

$ErrorActionPreference = 'Stop'
$stoppedText = [System.Net.WebUtility]::HtmlDecode('&#24050;&#20572;&#27490;')
$tapToStartText = [System.Net.WebUtility]::HtmlDecode('&#28857;&#27492;&#21551;&#21160;')
$runningText = [System.Net.WebUtility]::HtmlDecode('&#36816;&#34892;&#20013;')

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

function Tap-Control($Node) {
    if ($Node.bounds -notmatch '^\[(\d+),(\d+)\]\[(\d+),(\d+)\]$') {
        throw 'Invalid UI control bounds.'
    }
    $x = [int](([int]$Matches[1] + [int]$Matches[3]) / 2)
    $y = [int](([int]$Matches[2] + [int]$Matches[4]) / 2)
    Invoke-Adb @('shell', 'input', 'tap', "$x", "$y") | Out-Null
}

function Test-VpnConnected {
    param([string]$ConnectivityDump)
    if ([string]::IsNullOrWhiteSpace($ConnectivityDump)) { return $false }
    foreach ($line in ($ConnectivityDump -split "`r?`n")) {
        if ($line -match 'VPN CONNECTED' -and ($line -match 'sessionId=Clash' -or $line -match 'InterfaceName:\s*tun\d+')) {
            return $true
        }
    }
    return $false
}

function Test-MclashServiceDump {
    param(
        [string]$ServicesDump,
        [string]$ConnectivityDump = ''
    )
    if ([string]::IsNullOrWhiteSpace($ServicesDump)) { return $false }

    $records = $ServicesDump -split '(?m)(?=^\s*\*\s+ServiceRecord\{)'
    foreach ($record in $records) {
        if ($record -match [regex]::Escape("${Package}/com.github.kr328.clash.service.TunService")) {
            if ($record -match 'isForeground=true' -and $record -match 'startRequested=true') {
                if ([string]::IsNullOrWhiteSpace($ConnectivityDump) -or (Test-VpnConnected -ConnectivityDump $ConnectivityDump)) {
                    return $true
                }
            }
        }
        if ($record -match [regex]::Escape("${Package}/com.github.kr328.clash.service.ClashService")) {
            if ($record -match 'isForeground=true' -and $record -match 'startRequested=true') {
                return $true
            }
        }
    }
    return $false
}

function Test-MclashProxyRunning {
    $servicesDump = Invoke-Adb @('shell', 'dumpsys', 'activity', 'services', $Package)
    if ($servicesDump -match [regex]::Escape("${Package}/com.github.kr328.clash.service.TunService")) {
        $connectivityDump = Invoke-Adb @('shell', 'dumpsys', 'connectivity')
        return (Test-MclashServiceDump -ServicesDump $servicesDump -ConnectivityDump $connectivityDump)
    }
    return (Test-MclashServiceDump -ServicesDump $servicesDump)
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

function Find-MclashStartCard($Ui) {
    $cards = @($Ui.SelectNodes('.//node') | Where-Object {
        $_.package -eq $Package -and
        $_.class -eq 'com.github.kr328.clash.design.view.LargeActionCard' -and
        $_.clickable -eq 'true' -and
        $_.enabled -eq 'true'
    })
    foreach ($card in $cards) {
        $texts = @($card.SelectNodes('.//node') | ForEach-Object { $_.text } | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
        $joined = $texts -join ' '
        if ($joined -match [regex]::Escape($runningText) -or $joined -match '(?i)\bRunning\b') {
            continue
        }
        if ($joined -match [regex]::Escape($stoppedText) -or
            $joined -match [regex]::Escape($tapToStartText) -or
            $joined -match '(?i)\bStopped\b' -or
            $joined -match '(?i)Tap to start') {
            return $card
        }
    }
    return $null
}

function Wait-MclashProxyRunning([int]$Checks = 3, [int]$DelaySeconds = 2) {
    for ($i = 0; $i -lt $Checks; $i++) {
        if (Test-MclashProxyRunning) { return $true }
        Start-Sleep -Seconds $DelaySeconds
    }
    return (Test-MclashProxyRunning)
}

function Ensure-MclashProxy {
    if (Test-MclashProxyRunning) {
        Write-Host 'Mclash proxy service is already running.'
        return
    }

    for ($attempt = 1; $attempt -le 3; $attempt++) {
        Write-Host "Mclash proxy startup attempt $attempt/3"

        try {
            Write-Host 'Sending START_CLASH intent to Mclash ExternalControlActivity.'
            Invoke-Adb @(
                'shell', 'am', 'start',
                '-n', "${Package}/com.github.kr328.clash.ExternalControlActivity",
                '-a', "${Package}.action.START_CLASH"
            ) | Out-Null
        }
        catch {
            Write-Warning "START_CLASH intent failed: $($_.Exception.Message)"
        }

        Start-Sleep -Seconds 2
        if (Wait-MclashProxyRunning -Checks 2 -DelaySeconds 2) {
            Write-Host 'Mclash proxy service confirmed running.'
            return
        }

        # Fallback: inspect UI for VPN consent dialog or tap Mclash main status card.
        try {
            $ui = Get-AndroidUi
            if (Confirm-VpnDialogIfPresent $ui) {
                Start-Sleep -Seconds 2
                if (Wait-MclashProxyRunning -Checks 3 -DelaySeconds 2) {
                    Write-Host 'Mclash proxy service confirmed running after VPN confirmation.'
                    return
                }
            }
        }
        catch {
            Write-Warning $_.Exception.Message
        }

        Write-Host 'Opening Mclash main screen to check status card.'
        Invoke-Adb @('shell', 'monkey', '-p', $Package, '-c', 'android.intent.category.LAUNCHER', '1') | Out-Null
        Start-Sleep -Seconds 2

        for ($step = 0; $step -lt 3; $step++) {
            if (Test-MclashProxyRunning) {
                Write-Host 'Mclash proxy service confirmed running.'
                return
            }

            try { $ui = Get-AndroidUi }
            catch {
                Write-Warning $_.Exception.Message
                Start-Sleep -Seconds 2
                continue
            }

            if (Confirm-VpnDialogIfPresent $ui) {
                Start-Sleep -Seconds 2
                continue
            }

            $startCard = Find-MclashStartCard $ui
            if ($null -ne $startCard) {
                Write-Host 'Tapping Mclash stopped status card to start proxy service.'
                Tap-Control $startCard
                Start-Sleep -Seconds 3
                continue
            }

            Start-Sleep -Seconds 2
        }

        if (Test-MclashProxyRunning) {
            Write-Host 'Mclash proxy service confirmed running.'
            return
        }
    }

    throw 'Mclash proxy service was not confirmed running after 3 attempts. Game and Stage 0 will not be started.'
}

if ($MyInvocation.InvocationName -ne '.') {
    $remoteXml = "/sdcard/duel-mclash-$PID.xml"
    $remoteJar = "/data/local/tmp/duel-mclash-$PID.jar"
    try {
        Ensure-MclashProxy
    }
    catch {
        Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
        $logDir = Join-Path $env:LOCALAPPDATA 'DuelLinkBot\logs'
        New-Item -ItemType Directory -Path $logDir -Force | Out-Null
        $diagnostic = Join-Path $logDir ("mclash-failed-{0}-{1}" -f (Get-Date -Format 'yyyyMMdd-HHmmss'), $PID)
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
