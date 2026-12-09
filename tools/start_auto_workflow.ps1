[CmdletBinding()]
param(
    [ValidateRange(0, 300)]
    [int]$DelaySeconds = 15
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$workflow = Join-Path $root "auto_workflow.bat"
$logDir = Join-Path $env:LOCALAPPDATA "DuelLinkBot\logs"
$result = 1

try {
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
    $log = Join-Path $logDir ("startup-{0}-{1}.log" -f (Get-Date -Format "yyyyMMdd-HHmmss"), $PID)
    "Started: $(Get-Date -Format o)`r`nWorkflow: $workflow" | Set-Content -LiteralPath $log
    Write-Host "Startup log: $log"
    Start-Sleep -Seconds $DelaySeconds

    $deadline = (Get-Date).AddSeconds(120)
    while (-not (Test-Path -LiteralPath $workflow -PathType Leaf)) {
        if ((Get-Date) -ge $deadline) {
            throw "Workflow unavailable after waiting 120 seconds: $workflow"
        }
        Start-Sleep -Seconds 2
    }

    $arguments = '/d /s /c ""{0}" --scheduled >>"{1}" 2>&1"' -f $workflow, $log
    $process = Start-Process -FilePath $env:ComSpec -ArgumentList $arguments `
        -WorkingDirectory $root -NoNewWindow -Wait -PassThru
    $result = $process.ExitCode
    "Finished: $(Get-Date -Format o); exit code: $result" | Add-Content -LiteralPath $log
    if ($result -ne 0) {
        Get-Content -LiteralPath $log -Tail 60 | Out-Host
        throw "Workflow failed with exit code $result. See $log"
    }
}
catch {
    $message = $_.Exception.Message
    if ($log -and (Test-Path -LiteralPath $log)) {
        "ERROR: $message" | Add-Content -LiteralPath $log
    }
    Write-Host "ERROR: $message" -ForegroundColor Red
    Read-Host "Press Enter to close this window" | Out-Null
    exit 1
}

exit $result
