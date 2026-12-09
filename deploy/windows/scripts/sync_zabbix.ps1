<#
.SYNOPSIS
    Synchronizes monitored Zabbix hosts and active problems via the Ubuntu Zabbix HTTP API.
.DESCRIPTION
    Intended for Windows Task Scheduler execution using the project virtual environment.
    Rotates zabbix_sync.log when it exceeds MaxLogSizeMB and exits non-zero if sync fails.
#>
[CmdletBinding()]
param(
    [string]$ProjectRoot = '',
    [int]$MaxLogSizeMB = 5,
    [int]$MaxLogArchives = 5
)

$ErrorActionPreference = 'Stop'

function Invoke-LogRotation {
    param(
        [string]$Path,
        [int]$MaxBytes,
        [int]$KeepArchives
    )
    if (-not (Test-Path $Path)) {
        return
    }
    $item = Get-Item -Path $Path
    if ($item.Length -lt $MaxBytes) {
        return
    }
    for ($i = $KeepArchives; $i -ge 1; $i--) {
        $src = if ($i -eq 1) { $Path } else { "$Path.$($i - 1)" }
        $dst = "$Path.$i"
        if (Test-Path $dst) {
            Remove-Item -Path $dst -Force
        }
        if (Test-Path $src) {
            Move-Item -Path $src -Destination $dst -Force
        }
    }
}

if (-not $ProjectRoot) {
    $ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
}

$PythonExe = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$BackendDir = Join-Path $ProjectRoot 'backend'
$ManagePy = Join-Path $BackendDir 'manage.py'
$LogsDir = Join-Path $ProjectRoot 'logs'
$LogFile = Join-Path $LogsDir 'zabbix_sync.log'

if (-not (Test-Path $PythonExe)) {
    throw "Virtual environment Python not found at '$PythonExe'."
}
if (-not (Test-Path $ManagePy)) {
    throw "Django manage.py not found at '$ManagePy'."
}
if (-not (Test-Path $LogsDir)) {
    New-Item -ItemType Directory -Path $LogsDir | Out-Null
}

$MaxBytes = [Math]::Max(1, $MaxLogSizeMB) * 1MB
Invoke-LogRotation -Path $LogFile -MaxBytes $MaxBytes -KeepArchives ([Math]::Max(1, $MaxLogArchives))

$Timestamp = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
Push-Location $BackendDir
try {
    $prevErrorAction = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $rawOutput = & $PythonExe $ManagePy sync_zabbix 2>&1
        $exitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $prevErrorAction
    }

    $lines = @($rawOutput | ForEach-Object { $_.ToString().Trim() } | Where-Object { $_ })
    $summary = if ($lines.Count -gt 0) { $lines -join ' | ' } else { '(no output)' }
    Add-Content -Path $LogFile -Value "[$Timestamp] (exit=$exitCode) $summary" -Encoding UTF8

    if ($exitCode -ne 0) {
        Write-Error "sync_zabbix failed with exit code ${exitCode}: $summary" -ErrorAction Continue
        exit $exitCode
    }
}
finally {
    Pop-Location
}
