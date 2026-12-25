param(
    [Parameter(Mandatory = $true)][string]$AdbExe,
    [string]$MuMuManager = '',
    [string]$VmIndex = '0',
    [string]$DefaultDevice = '127.0.0.1:16384',
    [string]$OutFile = ''
)

$ErrorActionPreference = 'SilentlyContinue'

if ($OutFile -and (Test-Path -LiteralPath $OutFile)) {
    Remove-Item -LiteralPath $OutFile -Force -ErrorAction SilentlyContinue
}

$candidates = New-Object System.Collections.Generic.List[string]
function Add-Candidate([string]$serial) {
    if ([string]::IsNullOrWhiteSpace($serial)) { return }
    $trimmed = $serial.Trim()
    if (-not $candidates.Contains($trimmed)) {
        $candidates.Add($trimmed)
    }
}

# 1. Prefer live MuMuManager metadata when RPC is available.
if ($MuMuManager -and (Test-Path -LiteralPath $MuMuManager)) {
    try {
        $infoRaw = & $MuMuManager info -v $VmIndex 2>$null
        if ($LASTEXITCODE -eq 0 -and $infoRaw) {
            $info = $infoRaw | ConvertFrom-Json
            if ($info.adb_host_ip -and $info.adb_port) {
                Add-Candidate "$($info.adb_host_ip):$($info.adb_port)"
            }
        }
    } catch {}
}

# 2. Check devices already attached to ADB (loopback TCP serials first, then emulator-XXXX).
$attachedRaw = & $AdbExe devices 2>$null
$attachedEmulators = New-Object System.Collections.Generic.List[string]
foreach ($line in $attachedRaw) {
    if ($line -match '^(127\.0\.0\.1:\d+)\s+device$') {
        Add-Candidate $Matches[1]
    } elseif ($line -match '^(emulator-\d+)\s+device$') {
        $attachedEmulators.Add($Matches[1])
    }
}

# 3. Fallback to configured default and common MuMu ports before bare emulator-* serials.
Add-Candidate $DefaultDevice
Add-Candidate '127.0.0.1:16384'
Add-Candidate '127.0.0.1:16385'
Add-Candidate '127.0.0.1:7555'
foreach ($emu in $attachedEmulators) {
    Add-Candidate $emu
}

function Test-TcpEndpoint([string]$endpoint) {
    $parts = $endpoint -split ':', 2
    if ($parts.Count -ne 2) { return $false }
    $port = 0
    if (-not [int]::TryParse($parts[1], [ref]$port)) { return $false }
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync($parts[0], $port)
        return $task.Wait(250) -and $client.Connected
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

foreach ($cand in $candidates) {
    if ($cand -like '*:*') {
        if (-not (Test-TcpEndpoint $cand)) { continue }
        & $AdbExe connect $cand *> $null
    }
    $state = (& $AdbExe -s $cand get-state 2>$null | Out-String).Trim()
    if ($state -eq 'device') {
        if ($OutFile) {
            [System.IO.File]::WriteAllText($OutFile, $cand, [System.Text.UTF8Encoding]::new($false))
        }
        Write-Output $cand
        exit 0
    }
}

exit 1
