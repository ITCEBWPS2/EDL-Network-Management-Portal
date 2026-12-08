<#
.SYNOPSIS
    Installs the EDL Network Management Portal as a Windows Service using NSSM.
.DESCRIPTION
    Configures NSSM to launch Waitress via the project virtual environment without
    modifying system Python or duplicating the Django codebase. Supports dedicated
    least-privilege service accounts (strongly recommended for production).
.PARAMETER ServiceName
    Windows service name (default: EDLNetworkPortal).
.PARAMETER ProjectRoot
    Path to the EDL portal root directory (defaults to 3 levels above this script).
.PARAMETER NssmPath
    Optional explicit path to nssm.exe if not available on PATH.
.PARAMETER ServiceAccount
    Optional Windows account name (e.g., .\edlportal or NT AUTHORITY\NetworkService).
    If omitted, defaults to NT AUTHORITY\LocalService unless LocalSystem is explicitly desired;
    using a dedicated least-privilege service account with read/execute on the app folder,
    read-only ACL on .env, and modify ACL on logs\ is recommended.
.PARAMETER ServicePassword
    Password for custom local/domain ServiceAccount (leave blank for built-in accounts or gMSA).
#>
[CmdletBinding()]
param(
    [string]$ServiceName = 'EDLNetworkPortal',
    [string]$ProjectRoot = '',
    [string]$NssmPath = '',
    [string]$ServiceAccount = '',
    [string]$ServicePassword = ''
)

$ErrorActionPreference = 'Stop'

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this script in an elevated Administrator PowerShell session.'
}

if (-not $ProjectRoot) {
    $ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
}

$PythonExe = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$WaitressScript = Join-Path $ProjectRoot 'deploy\windows\scripts\run_waitress.py'
$EnvFile = Join-Path $ProjectRoot '.env'
$LogsDir = Join-Path $ProjectRoot 'logs'

if (-not (Test-Path $PythonExe)) {
    throw "Virtual environment Python not found at '$PythonExe'. Create .venv and install requirements first."
}
if (-not (Test-Path $WaitressScript)) {
    throw "Waitress launcher not found at '$WaitressScript'."
}
if (-not (Test-Path $EnvFile)) {
    throw "Environment file not found at '$EnvFile'. Copy deploy\windows\config\.env.windows.example to .env first."
}

if (-not $NssmPath) {
    $cmd = Get-Command 'nssm.exe' -ErrorAction SilentlyContinue
    if ($cmd) {
        $NssmPath = $cmd.Source
    }
    elseif (Test-Path 'C:\Program Files\nssm\win64\nssm.exe') {
        $NssmPath = 'C:\Program Files\nssm\win64\nssm.exe'
    }
    elseif (Test-Path 'C:\nssm\win64\nssm.exe') {
        $NssmPath = 'C:\nssm\win64\nssm.exe'
    }
    else {
        throw 'nssm.exe was not found on PATH or standard locations. Install NSSM or pass -NssmPath.'
    }
}

$existing = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($existing) {
    throw "Service '$ServiceName' already exists (Status: $($existing.Status)). Remove it first with: & `"$NssmPath`" remove $ServiceName confirm"
}

if (-not (Test-Path $LogsDir)) {
    New-Item -ItemType Directory -Path $LogsDir | Out-Null
}

$StdoutLog = Join-Path $LogsDir 'waitress_stdout.log'
$StderrLog = Join-Path $LogsDir 'waitress_stderr.log'
$QuotedScriptArg = if ($WaitressScript -match '\s') { "`"$WaitressScript`"" } else { $WaitressScript }

function Invoke-Nssm {
    param([string[]]$Arguments)
    & $NssmPath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "NSSM command failed ($LASTEXITCODE): nssm $($Arguments -join ' ')"
    }
}

Invoke-Nssm @('install', $ServiceName, $PythonExe)
Invoke-Nssm @('set', $ServiceName, 'AppParameters', $QuotedScriptArg)
Invoke-Nssm @('set', $ServiceName, 'AppDirectory', $ProjectRoot)
Invoke-Nssm @('set', $ServiceName, 'DisplayName', 'EDL Network Management Portal (Waitress)')
Invoke-Nssm @('set', $ServiceName, 'Description', 'Serves the EDL Network Management Portal Django WSGI application via Waitress.')
Invoke-Nssm @('set', $ServiceName, 'Start', 'SERVICE_AUTO_START')
Invoke-Nssm @('set', $ServiceName, 'AppEnvironmentExtra', 'PYTHONUTF8=1', 'PYTHONUNBUFFERED=1')
Invoke-Nssm @('set', $ServiceName, 'AppStdout', $StdoutLog)
Invoke-Nssm @('set', $ServiceName, 'AppStderr', $StderrLog)
Invoke-Nssm @('set', $ServiceName, 'AppRotateFiles', '1')
Invoke-Nssm @('set', $ServiceName, 'AppRotateOnline', '1')
Invoke-Nssm @('set', $ServiceName, 'AppRotateBytes', '10485760')
Invoke-Nssm @('set', $ServiceName, 'AppRestartDelay', '5000')

if ($ServiceAccount) {
    if ($ServicePassword) {
        Invoke-Nssm @('set', $ServiceName, 'ObjectName', $ServiceAccount, $ServicePassword)
    }
    else {
        Invoke-Nssm @('set', $ServiceName, 'ObjectName', $ServiceAccount)
    }
    Write-Host "Configured service logon account: $ServiceAccount" -ForegroundColor Cyan
}
else {
    Write-Warning "No -ServiceAccount specified; service currently uses LocalSystem. For production, pass -ServiceAccount (e.g., .\edlportal) with least-privilege NTFS ACLs."
}

Write-Host "Service '$ServiceName' installed successfully." -ForegroundColor Green
Write-Host "Start it with: Start-Service -Name '$ServiceName'"
