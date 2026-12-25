$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\ensure_mclash_proxy.ps1" -AdbExe 'unused' -Device 'unused'

function Assert($Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}

$tunRunningServices = @"
ACTIVITY MANAGER SERVICES (dumpsys activity services)
  User 0 active services:
  * ServiceRecord{ebf2cd1 u0 ${Package}/com.github.kr328.clash.service.RemoteService}
    packageName=${Package}
    startForegroundCount=0
  * ServiceRecord{7d743fa u0 ${Package}/com.github.kr328.clash.service.TunService}
    packageName=${Package}
    isForeground=true foregroundId=1
    startRequested=true delayedStop=false
"@

$remoteOnlyServices = @"
ACTIVITY MANAGER SERVICES (dumpsys activity services)
  User 0 active services:
  * ServiceRecord{ebf2cd1 u0 ${Package}/com.github.kr328.clash.service.RemoteService}
    packageName=${Package}
    startForegroundCount=0
"@

$clashOnlyServices = @"
ACTIVITY MANAGER SERVICES (dumpsys activity services)
  User 0 active services:
  * ServiceRecord{7d743fa u0 ${Package}/com.github.kr328.clash.service.ClashService}
    packageName=${Package}
    isForeground=true foregroundId=1
    startRequested=true delayedStop=false
"@

$vpnConnectedDump = '  NetworkAgentInfo{network{101} ni{VPN CONNECTED extra: } lp{{InterfaceName: tun0}} nc{[TransportInfo: <VpnTransportInfo{type=1, sessionId=Clash}>]}}'
$vpnDisconnectedDump = '  NetworkAgentInfo{network{100} ni{WIFI CONNECTED extra: } lp{{InterfaceName: wlan0}}}'

Assert (Test-MclashServiceDump -ServicesDump $tunRunningServices -ConnectivityDump $vpnConnectedDump) 'Active TunService + connected VPN must pass.'
Assert (-not (Test-MclashServiceDump -ServicesDump $tunRunningServices -ConnectivityDump $vpnDisconnectedDump)) 'TunService without connected VPN must not pass.'
Assert (-not (Test-MclashServiceDump -ServicesDump $remoteOnlyServices -ConnectivityDump $vpnConnectedDump)) 'RemoteService alone must not pass.'
Assert (Test-MclashServiceDump -ServicesDump $clashOnlyServices) 'Active foreground ClashService must pass.'

[xml]$stoppedUi = @"
<hierarchy>
  <node package="${Package}" class="com.github.kr328.clash.design.view.LargeActionCard" enabled="true" clickable="true" bounds="[45,143][705,271]">
    <node resource-id="${Package}:id/text_view" text="$stoppedText"/>
    <node resource-id="${Package}:id/subtext_view" text="$tapToStartText"/>
  </node>
</hierarchy>
"@

[xml]$runningUi = @"
<hierarchy>
  <node package="${Package}" class="com.github.kr328.clash.design.view.LargeActionCard" enabled="true" clickable="true" bounds="[45,143][705,271]">
    <node resource-id="${Package}:id/text_view" text="$runningText"/>
    <node resource-id="${Package}:id/subtext_view" text="1.2 MiB"/>
  </node>
</hierarchy>
"@

[xml]$vpnDialogUi = @"
<hierarchy>
  <node package="com.android.vpndialogs" resource-id="android:id/button1" enabled="true" clickable="true" bounds="[500,800][660,880]" text="OK"/>
</hierarchy>
"@

Assert ($null -ne (Find-MclashStartCard $stoppedUi)) 'Stopped status card must be detected.'
Assert ($null -eq (Find-MclashStartCard $runningUi)) 'Running status card must never be tapped.'

# Scenario 1: Already running -> exits immediately without sending intent or tapping.
function Start-Sleep { param($Seconds) }
$script:adbCalls = @()
function Invoke-Adb { param([string[]]$Arguments) $script:adbCalls += ($Arguments -join ' '); return '' }
function Test-MclashProxyRunning { return $true }
Ensure-MclashProxy
Assert ($script:adbCalls.Count -eq 0) 'Already-running Mclash should not invoke any ADB start commands.'

# Scenario 2: Starts cleanly via START_CLASH ExternalControlActivity intent.
$script:adbCalls = @()
$script:checks = 0
function Test-MclashProxyRunning {
    $script:checks++
    return ($script:checks -ge 2)
}
Ensure-MclashProxy
Assert (($script:adbCalls | Where-Object { $_ -like "*${Package}.action.START_CLASH*" }).Count -eq 1) 'START_CLASH intent should be sent once.'

# Scenario 3: START_CLASH triggers VPN confirmation dialog -> dialog confirmed -> proxy becomes running.
$script:adbCalls = @()
$script:taps = 0
$script:vpnConfirmed = $false
function Tap-Control { param($Node) $script:taps++; $script:vpnConfirmed = $true }
function Get-AndroidUi { return $vpnDialogUi }
function Test-MclashProxyRunning { return $script:vpnConfirmed }
Ensure-MclashProxy
Assert ($script:taps -eq 1) 'VPN permission dialog OK button should be tapped.'

# Scenario 4: Intent alone does not start -> fallback taps stopped status card on main UI.
$script:adbCalls = @()
$script:taps = 0
$script:cardTapped = $false
function Tap-Control { param($Node) $script:taps++; $script:cardTapped = $true }
function Get-AndroidUi { return $stoppedUi }
function Test-MclashProxyRunning { return $script:cardTapped }
Ensure-MclashProxy
Assert ($script:taps -eq 1) 'Stopped card fallback should be tapped once.'

# Scenario 5: Proxy never becomes active -> fails after 3 attempts without tapping running UI.
$script:taps = 0
function Get-AndroidUi { return $runningUi }
function Test-MclashProxyRunning { return $false }
$failed = $false
try { Ensure-MclashProxy }
catch {
    if ($_.Exception.Message -notlike '*not confirmed running after 3 attempts*') { throw }
    $failed = $true
}
Assert $failed 'Unconfirmed proxy startup must fail loudly.'
Assert ($script:taps -eq 0) 'Running status card must never be tapped on failure.'

Write-Host 'All Mclash proxy checks passed.'
