$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\ensure_uu_acceleration.ps1" -AdbExe 'unused' -Device 'unused'

function Assert($Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}

$uuRunningServices = @"
ACTIVITY MANAGER SERVICES (dumpsys activity services)
  User 0 active services:
  * ServiceRecord{9b22e02 u0 ${Package}/.vpn.UUVpnService3}
    packageName=${Package}
    isForeground=true foregroundId=2131296279
    startRequested=true delayedStop=false
"@

$uuOtherServiceOnly = @"
ACTIVITY MANAGER SERVICES (dumpsys activity services)
  User 0 active services:
  * ServiceRecord{82b979e u0 ${Package}/com.qq.e.comm.DownloadService}
    packageName=${Package}
    startForegroundCount=0
"@

$uuVpnConnectedDump = "  NetworkAgentInfo{network{102} ni{VPN CONNECTED extra: } lp{{InterfaceName: tun0}} nc{[TransportInfo: <VpnTransportInfo{type=1, sessionId=UU$boostText}>]}}"
$wifiOnlyDump = '  NetworkAgentInfo{network{100} ni{WIFI CONNECTED extra: } lp{{InterfaceName: wlan0}}}'

Assert (Test-UuServiceDump -ServicesDump $uuRunningServices -ConnectivityDump $uuVpnConnectedDump) 'Active UUVpnService3 + connected VPN must pass.'
Assert (-not (Test-UuServiceDump -ServicesDump $uuRunningServices -ConnectivityDump $wifiOnlyDump)) 'UUVpnService3 without connected VPN must not pass.'
Assert (-not (Test-UuServiceDump -ServicesDump $uuOtherServiceOnly -ConnectivityDump $uuVpnConnectedDump)) 'DownloadService alone must not pass.'

[xml]$loginUi = @"
<hierarchy>
  <node package="${Package}" resource-id="${Package}:id/cl_login_rect" enabled="true"/>
</hierarchy>
"@
Assert (Test-UuLoginScreen $loginUi) 'Login screen must be detected.'

[xml]$popupUi = @"
<hierarchy>
  <node package="${Package}" resource-id="${Package}:id/banner_img" enabled="true"/>
  <node package="${Package}" resource-id="${Package}:id/close" enabled="true" clickable="true" bounds="[793,208][871,286]"/>
</hierarchy>
"@
Assert ($null -ne (Find-UuPopupCloseButton $popupUi)) 'Popup close button must be detected.'
Assert ($null -eq (Find-UuPopupCloseButton $loginUi)) 'Login screen must not be treated as a dismissible popup.'

[xml]$homeStoppedUi = @"
<hierarchy>
  <node package="${Package}" resource-id="${Package}:id/pager" enabled="true">
    <node package="${Package}" resource-id="${Package}:id/cl_boost_game" enabled="true">
      <node package="${Package}" resource-id="${Package}:id/title" text="${gameName} XYZ" enabled="true" clickable="true" bounds="[343,152][510,184]"/>
      <node package="${Package}" resource-id="${Package}:id/button" enabled="true" clickable="true" bounds="[928,161][1048,209]">
        <node package="${Package}" resource-id="${Package}:id/button_title" text="$boostText" enabled="true"/>
      </node>
    </node>
  </node>
</hierarchy>
"@

[xml]$homeBoostingUi = @"
<hierarchy>
  <node package="${Package}" resource-id="${Package}:id/pager" enabled="true">
    <node package="${Package}" resource-id="${Package}:id/cl_boost_game" enabled="true">
      <node package="${Package}" resource-id="${Package}:id/title" text="${gameName} XYZ" enabled="true" clickable="true" bounds="[343,152][510,184]"/>
      <node package="${Package}" resource-id="${Package}:id/sub_title" text="${boostingText}..." enabled="true"/>
      <node package="${Package}" resource-id="${Package}:id/time" text="00:02:55" enabled="true" clickable="true" bounds="[928,161][1048,209]"/>
    </node>
  </node>
</hierarchy>
"@

[xml]$detailBoostingUi = @"
<hierarchy>
  <node package="${Package}" resource-id="${Package}:id/boost3_root" enabled="true">
    <node package="${Package}" resource-id="${Package}:id/boost3_back" enabled="true" clickable="true" bounds="[0,0][72,72]"/>
    <node package="${Package}" resource-id="${Package}:id/game_name_small" text="${gameName} XYZ" enabled="true"/>
    <node package="${Package}" resource-id="${Package}:id/boost3_stop" text="stop" enabled="true" clickable="true" bounds="[648,624][919,684]"/>
    <node package="${Package}" resource-id="${Package}:id/boost3_open_game" text="$openGameText" enabled="true" clickable="true" bounds="[931,624][1202,684]"/>
  </node>
</hierarchy>
"@

[xml]$detailOtherGameUi = @"
<hierarchy>
  <node package="${Package}" resource-id="${Package}:id/boost3_root" enabled="true">
    <node package="${Package}" resource-id="${Package}:id/boost3_back" enabled="true" clickable="true" bounds="[0,0][72,72]"/>
    <node package="${Package}" resource-id="${Package}:id/game_name_small" text="Other Game" enabled="true"/>
    <node package="${Package}" resource-id="${Package}:id/boost3_open_game" text="$openGameText" enabled="true" clickable="true" bounds="[931,624][1202,684]"/>
  </node>
</hierarchy>
"@

[xml]$vpnDialogUi = @"
<hierarchy>
  <node package="com.android.vpndialogs" resource-id="android:id/button1" enabled="true" clickable="true" bounds="[500,800][660,880]" text="OK"/>
</hierarchy>
"@

[xml]$compressedHomeStoppedUi = @"
<hierarchy>
  <node package="${Package}" resource-id="${Package}:id/pager" enabled="true">
    <node package="${Package}" resource-id="${Package}:id/action_container" enabled="false">
      <node package="${Package}" resource-id="${Package}:id/title" text="${gameName} XYZ" enabled="true" clickable="true" bounds="[343,152][510,184]"/>
      <node package="${Package}" resource-id="${Package}:id/button" enabled="true" clickable="true" bounds="[928,161][1048,209]">
        <node package="${Package}" resource-id="${Package}:id/button_title" text="$boostText" enabled="true"/>
      </node>
    </node>
  </node>
</hierarchy>
"@

$stoppedAction = Find-UuHomeGameAction $homeStoppedUi
Assert ($null -ne $stoppedAction -and $stoppedAction.Action -eq 'boost' -and $stoppedAction.Node.'resource-id' -eq "${Package}:id/button") 'Stopped home card must yield boost button.'

$compressedStoppedAction = Find-UuHomeGameAction $compressedHomeStoppedUi
Assert ($null -ne $compressedStoppedAction -and $compressedStoppedAction.Action -eq 'boost' -and $compressedStoppedAction.Node.'resource-id' -eq "${Package}:id/button") 'Compressed XML home card without cl_boost_game must yield boost button.'

$boostingAction = Find-UuHomeGameAction $homeBoostingUi
Assert ($null -ne $boostingAction -and $boostingAction.Action -eq 'open_detail') 'Boosting home card must open detail screen.'

Assert ($null -ne (Find-UuDetailOpenGameButton $detailBoostingUi)) 'Detail screen for Duel Links must expose Open Game button.'
Assert ($null -eq (Find-UuDetailOpenGameButton $detailOtherGameUi)) 'Detail screen for another game must not expose Open Game button.'
Assert ($null -ne (Find-UuDetailBackButton $detailOtherGameUi)) 'Detail screen for another game must expose back button.'

function Start-Sleep { param($Seconds) }
function Invoke-Adb { param([string[]]$Arguments) return '' }

# Scenario 1: Already accelerating and game is foreground -> returns without tapping.
$script:taps = @()
function Tap-Control { param($Node) $script:taps += $Node.'resource-id' }
function Test-UuAccelerationRunning { return $true }
function Test-GameForeground { return $true }
Ensure-UuAcceleration
Assert ($script:taps.Count -eq 0) 'Already-running UU + foreground game should not tap UI.'

# Scenario 2: Home screen stopped -> taps boost -> VPN connects and UU auto-launches game.
$script:taps = @()
$script:boosted = $false
function Tap-Control {
    param($Node)
    $script:taps += $Node.'resource-id'
    if ($Node.'resource-id' -eq "${Package}:id/button") { $script:boosted = $true }
}
function Get-AndroidUi { return $homeStoppedUi }
function Test-UuAccelerationRunning { return $script:boosted }
function Test-GameForeground { return $script:boosted }
Ensure-UuAcceleration
Assert ($script:taps.Count -eq 1 -and $script:taps[0] -eq "${Package}:id/button") 'Should tap UU boost button once.'

# Scenario 3: Home screen already boosting -> taps row -> detail screen -> taps Open Game.
$script:taps = @()
$script:step = 0
$script:openedGame = $false
function Tap-Control {
    param($Node)
    $script:taps += $Node.'resource-id'
    if ($Node.'resource-id' -eq "${Package}:id/boost3_open_game") { $script:openedGame = $true }
}
function Get-AndroidUi {
    $script:step++
    if ($script:step -eq 1) { return $homeBoostingUi }
    return $detailBoostingUi
}
function Test-UuAccelerationRunning { return $true }
function Test-GameForeground { return $script:openedGame }
Ensure-UuAcceleration
Assert ($script:taps.Count -eq 2 -and $script:taps[1] -eq "${Package}:id/boost3_open_game") 'Should open detail screen then tap Open Game.'

# Scenario 4: Popup dismissed, VPN dialog confirmed, then Open Game tapped.
$script:taps = @()
$script:step = 0
$script:openedGame = $false
$script:vpnRunning = $false
function Tap-Control {
    param($Node)
    $script:taps += $Node.'resource-id'
    if ($Node.'resource-id' -eq 'android:id/button1') { $script:vpnRunning = $true }
    if ($Node.'resource-id' -eq "${Package}:id/boost3_open_game") { $script:openedGame = $true }
}
function Get-AndroidUi {
    $script:step++
    if ($script:step -eq 1) { return $popupUi }
    if ($script:step -eq 2) { return $vpnDialogUi }
    return $detailBoostingUi
}
function Test-UuAccelerationRunning { return $script:vpnRunning }
function Test-GameForeground { return $script:openedGame }
Ensure-UuAcceleration
Assert ($script:taps -contains "${Package}:id/close" -and $script:taps -contains 'android:id/button1' -and $script:taps -contains "${Package}:id/boost3_open_game") 'Should dismiss popup, confirm VPN, and tap Open Game.'

# Scenario 5: Not logged in -> fails immediately without tapping close.
$script:taps = @()
function Get-AndroidUi { return $loginUi }
function Test-UuAccelerationRunning { return $false }
function Test-GameForeground { return $false }
$loginFailed = $false
try { Ensure-UuAcceleration }
catch {
    if ($_.Exception.Message -notlike '*not logged in*') { throw }
    $loginFailed = $true
}
Assert ($loginFailed -and $script:taps.Count -eq 0) 'Login screen must fail loudly without tapping.'

Write-Host 'All UU acceleration checks passed.'
