<#
.SYNOPSIS
    Restores a verified MongoDB Atlas backup for EDL Network Management Portal on Windows.
.DESCRIPTION
    Requires Administrator privileges, explicit confirmation (-Force or interactive prompt),
    mandatory SHA-256 verification (unless -SkipChecksum is passed), and an automatic pre-restore
    safety backup before modifying the target MongoDB database. Leaves the Windows service stopped
    if restoration or Django verification fails. Never prints MONGODB_URI credentials.
.PARAMETER BackupFile
    Full path to the .archive.gz mongodump archive.
.PARAMETER ServiceName
    Windows service name to pause during restore (default: EDLNetworkPortal).
.PARAMETER Force
    Bypass interactive confirmation prompt for automated recovery workflows.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$BackupFile,
    [string]$ServiceName = 'EDLNetworkPortal',
    [string]$ProjectRoot = '',
    [string]$PreRestoreBackupDir = 'C:\Backups\edl-portal\pre_restore',
    [string]$MongorestorePath = '',
    [string]$MongodumpPath = '',
    [switch]$Force,
    [switch]$SkipChecksum,
    [switch]$SkipPreRestoreBackup
)

$ErrorActionPreference = 'Stop'

function Import-DotEnv {
    param([string]$Path)
    $vars = @{}
    foreach ($rawLine in Get-Content -Path $Path -Encoding UTF8) {
        $line = $rawLine.Trim()
        if (-not $line -or $line.StartsWith('#')) {
            continue
        }
        $eqIdx = $line.IndexOf('=')
        if ($eqIdx -lt 1) {
            continue
        }
        $key = $line.Substring(0, $eqIdx).Trim()
        $val = $line.Substring($eqIdx + 1).Trim()
        if (($val.StartsWith('"') -and $val.EndsWith('"')) -or ($val.StartsWith("'") -and $val.EndsWith("'"))) {
            if ($val.Length -ge 2) {
                $val = $val.Substring(1, $val.Length - 2)
            }
        }
        $vars[$key] = $val
    }
    return $vars
}

function Find-MongoToolBinary {
    param(
        [string]$BinaryName,
        [string]$ExplicitPath = ''
    )
    if ($ExplicitPath) {
        if (Test-Path $ExplicitPath) {
            return $ExplicitPath
        }
        throw "Specified binary path not found: '$ExplicitPath'."
    }
    $cmd = Get-Command $BinaryName -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    foreach ($root in @('C:\Program Files\MongoDB\Tools', 'C:\Program Files\MongoDB\Database Tools')) {
        $dirs = Get-ChildItem -Path $root -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending
        foreach ($dir in $dirs) {
            $candidate = Join-Path $dir.FullName "bin\$BinaryName"
            if (Test-Path $candidate) {
                return $candidate
            }
        }
    }
    throw "$BinaryName was not found on PATH or under C:\Program Files\MongoDB\Tools\*\bin. Install MongoDB Database Tools first."
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run restore_db.ps1 in an elevated Administrator PowerShell session.'
}

if (-not (Test-Path $BackupFile)) {
    throw "Backup file not found: '$BackupFile'."
}

$HashFile = "${BackupFile}.sha256"
if (-not $SkipChecksum) {
    if (-not (Test-Path $HashFile)) {
        throw "Required checksum file not found at '$HashFile'. Pass -SkipChecksum only if you have independently verified the archive."
    }
    $expectedHash = (Get-Content -Path $HashFile -TotalCount 1).Split(' ', [System.StringSplitOptions]::RemoveEmptyEntries)[0].Trim().ToLowerInvariant()
    $actualHash = (Get-FileHash -Path $BackupFile -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($expectedHash -ne $actualHash) {
        throw "SHA-256 verification failed for '$BackupFile'. Expected $expectedHash, got $actualHash."
    }
    Write-Host 'SHA-256 checksum verified.' -ForegroundColor Cyan
}

if (-not $ProjectRoot) {
    $ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
}

$EnvFile = Join-Path $ProjectRoot '.env'
if (-not (Test-Path $EnvFile)) {
    throw "Required environment file not found at '$EnvFile'. Refusing to restore without explicit MongoDB configuration."
}

$EnvMap = Import-DotEnv -Path $EnvFile
$MongoUri = if ($EnvMap.ContainsKey('MONGODB_URI')) { $EnvMap['MONGODB_URI'] } else { '' }
if (-not $MongoUri) {
    throw "MONGODB_URI is missing or empty in '$EnvFile'."
}
$DbName = if ($EnvMap.ContainsKey('MONGODB_DB_NAME') -and $EnvMap['MONGODB_DB_NAME']) {
    $EnvMap['MONGODB_DB_NAME']
} else {
    'edl_network_portal'
}

if (-not $Force) {
    if (-not [Environment]::UserInteractive) {
        throw 'Restore aborted: explicit confirmation is required. Re-run with -Force in non-interactive sessions.'
    }
    $reply = Read-Host "WARNING: This will drop collections and overwrite MongoDB database '$DbName' from '$BackupFile'. Type RESTORE to proceed"
    if ($reply -cne 'RESTORE') {
        throw 'Restore cancelled by operator.'
    }
}

$PythonExe = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$BackendDir = Join-Path $ProjectRoot 'backend'
$ManagePy = Join-Path $BackendDir 'manage.py'
$BackupScript = Join-Path $PSScriptRoot 'backup_db.ps1'

$svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
$wasRunning = $false
if ($svc -and $svc.Status -eq 'Running') {
    $wasRunning = $true
    Write-Host "Stopping service '$ServiceName' before restore..."
    Stop-Service -Name $ServiceName -Force
    $svc.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(30))
}

if (-not $SkipPreRestoreBackup) {
    if (-not (Test-Path $BackupScript)) {
        throw "Pre-restore safety backup failed: '$BackupScript' not found."
    }
    Write-Host "Creating pre-restore safety backup under '$PreRestoreBackupDir'..." -ForegroundColor Cyan
    $backupArgs = @{
        BackupDir = $PreRestoreBackupDir
        ProjectRoot = $ProjectRoot
    }
    if ($MongodumpPath) {
        $backupArgs['MongodumpPath'] = $MongodumpPath
    }
    & $BackupScript @backupArgs
    if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) {
        throw "Pre-restore safety backup failed (exit $LASTEXITCODE). Service '$ServiceName' remains stopped."
    }
}

$Mongorestore = Find-MongoToolBinary -BinaryName 'mongorestore.exe' -ExplicitPath $MongorestorePath
$restoreSucceeded = $false
try {
    & $Mongorestore `
        "--uri=$MongoUri" `
        "--archive=$BackupFile" `
        '--gzip' `
        '--drop' `
        "--nsInclude=${DbName}.*"
    if ($LASTEXITCODE -ne 0) {
        throw "mongorestore.exe failed with exit code $LASTEXITCODE."
    }

    if (-not (Test-Path $PythonExe)) {
        throw "Virtual environment Python not found at '$PythonExe' for post-restore Django verification."
    }

    Push-Location $BackendDir
    try {
        & $PythonExe $ManagePy migrate --check
        if ($LASTEXITCODE -ne 0) {
            throw 'Django migration verification (migrate --check) failed after restore.'
        }
        & $PythonExe $ManagePy check
        if ($LASTEXITCODE -ne 0) {
            throw 'Django check failed after restore.'
        }
    }
    finally {
        Pop-Location
    }

    $restoreSucceeded = $true
    Write-Host "MongoDB restore and verification completed successfully for database '$DbName' from '$BackupFile'." -ForegroundColor Green
}
catch {
    Write-Error "Database restore failed: $($_.Exception.Message). Service '$ServiceName' will remain STOPPED. Review pre-restore backups under '$PreRestoreBackupDir'." -ErrorAction Continue
    throw
}
finally {
    if ($restoreSucceeded -and $wasRunning) {
        Write-Host "Restarting service '$ServiceName'..."
        Start-Service -Name $ServiceName
    }
}
