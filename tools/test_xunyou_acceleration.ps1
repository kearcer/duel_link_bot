$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\ensure_xunyou_acceleration.ps1" -AdbExe 'unused' -Device 'unused'

function Assert($Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}

[xml]$success = @"
<hierarchy><node resource-id="${Package}:id/tv_game_name_in_title" enabled="true" text="$gameName"/><node resource-id="${Package}:id/tv_accel_progress_title" enabled="true" text="$successText"/><node resource-id="${Package}:id/tv_stop_acc" enabled="true"/></hierarchy>
"@
Assert (Test-Acceleration $success) 'Expected game-specific success.'
$success.SelectSingleNode('//node[1]').SetAttribute('text', 'another game')
Assert (-not (Test-Acceleration $success)) 'Another game must not pass.'
$success.SelectSingleNode('//node[1]').SetAttribute('text', $gameName)
$success.SelectSingleNode('//node[2]').SetAttribute('text', 'connecting')
Assert (-not (Test-Acceleration $success)) 'Pending acceleration must not pass.'
$success.SelectSingleNode('//node[2]').SetAttribute('text', $successText)
$success.SelectSingleNode('//node[3]').SetAttribute('enabled', 'false')
Assert (-not (Test-Acceleration $success)) 'Incomplete success state must not pass.'
$success.SelectSingleNode('//node[3]').SetAttribute('enabled', 'true')

function Start-Sleep { param($Seconds) }
function Invoke-Adb { param([string[]]$Arguments) }
$script:taps = 0
function Tap-Control { param($Node) $script:taps++ }
$script:reads = 0
function Get-XunyouUi {
    $script:reads++
    if ($script:reads -eq 1) {
        return [xml]"<hierarchy><node resource-id='${Package}:id/iv_close_icon' enabled='true'/></hierarchy>"
    }
    return $success
}
Ensure-Acceleration
Assert ($script:taps -eq 1 -and $script:reads -eq 2) 'Known close control should be dismissed before success.'

$script:reads = 0
$script:tappedId = ''
function Tap-Control { param($Node) $script:taps++; $script:tappedId = $Node.'resource-id' }
function Get-XunyouUi {
    $script:reads++
    if ($script:reads -eq 1) {
        return [xml]@"
<hierarchy><node resource-id="${Package}:id/tv_game_name_in_title" enabled="true" text="$gameName"/><node resource-id="${Package}:id/layout_accel_button" enabled="true" clickable="true"><node resource-id="${Package}:id/tv_accel_button" enabled="true" clickable="false" text="$accelText"/></node></hierarchy>
"@
    }
    return $success
}
Ensure-Acceleration
Assert ($script:taps -eq 2 -and $script:reads -eq 2) 'Cold-start acceleration must be tapped before checking success.'
Assert ($script:tappedId -eq "${Package}:id/layout_accel_button") 'Tap the clickable container, not its nonclickable text.'

$script:reads = 0
function Get-XunyouUi { $script:reads++; return [xml]'<hierarchy/>' }
$rejected = $false
try { Ensure-Acceleration }
catch {
    if ($_.Exception.Message -notlike '*not confirmed after 3 attempts*') { throw }
    $rejected = $true
}
Assert ($rejected -and $script:reads -eq 18) 'Unknown popup must stop after bounded retries.'
Assert ($script:taps -eq 2) 'Unknown popup must not be tapped.'

$remoteXml = '/unused.xml'
$rejected = $false
# Restore the real reader to check exit-code-zero UI dump failures.
. "$PSScriptRoot\ensure_xunyou_acceleration.ps1" -AdbExe 'unused' -Device 'unused'
function Invoke-Adb { param([string[]]$Arguments) return 'ERROR: unrelated dump failure.' }
try { Get-XunyouUi }
catch { $rejected = $_.Exception.Message -like 'UI dump failed:*' }
Assert $rejected 'Unrecognized dump errors must never read stale XML.'

$remoteJar = '/data/local/tmp/test-xunyou.jar'
$script:catReads = 0
$script:snapshotFails = $false
$script:removedXml = 0
function Invoke-Adb {
    param([string[]]$Arguments)
    if ($Arguments[1] -eq 'rm') { $script:removedXml++; return }
    if ($Arguments[1] -eq 'uiautomator') { return 'ERROR: could not get idle state.' }
    if ($Arguments[0] -eq 'push') { return }
    if ($Arguments -contains 'app_process') {
        if ($script:snapshotFails) { return 'ERROR: no active root.' }
        return 'DUEL_UI_SNAPSHOT_OK'
    }
    if ($Arguments[1] -eq 'cat') { $script:catReads++; return $success.OuterXml }
    throw "Unexpected ADB arguments: $Arguments"
}
$snapshot = Get-XunyouUi
Assert (Test-Acceleration $snapshot) 'Non-idle snapshot must preserve game-specific success detection.'
Assert ($script:catReads -eq 1 -and $script:removedXml -eq 2) 'Remove stale XML before both dump methods.'
$script:snapshotFails = $true
$rejected = $false
try { Get-XunyouUi }
catch { $rejected = $_.Exception.Message -like 'UI snapshot failed:*' }
Assert ($rejected -and $script:catReads -eq 1) 'Failed non-idle snapshot must not read stale XML.'
Write-Host 'All Xunyou acceleration checks passed.'
