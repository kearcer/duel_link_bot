[CmdletBinding()]
param(
    [string]$TaskName = "AutoDuelLinks"
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$workflow = Join-Path $root "auto_workflow.bat"
$startupScript = Join-Path $PSScriptRoot "start_auto_workflow.ps1"
if (-not (Test-Path -LiteralPath $workflow -PathType Leaf)) {
    throw "Workflow batch file not found: $workflow"
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principalCheck = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principalCheck.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run this script from an elevated PowerShell window to register the highest-privilege task."
}

$action = New-ScheduledTaskAction `
    -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" `
    -Argument ('-NoProfile -ExecutionPolicy Bypass -File "{0}" -DelaySeconds 0' -f $startupScript) `
    -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
$trigger.Delay = "PT15S"
$taskPrincipal = New-ScheduledTaskPrincipal `
    -UserId $identity.Name `
    -LogonType Interactive `
    -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Principal $taskPrincipal `
    -Settings $settings `
    -Description "Starts MuMu and the configured Duel Links workflow at user logon." `
    -Force | Out-Null

Write-Host "Registered scheduled task '$TaskName' for $($identity.Name)."
Write-Host "It runs at logon after 15 seconds with highest privileges."
