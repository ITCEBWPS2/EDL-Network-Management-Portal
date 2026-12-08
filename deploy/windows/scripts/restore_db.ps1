<#
.SYNOPSIS
    Restores a verified EDL Network Management Portal backup on Windows.
.DESCRIPTION
    Requires Administrator privileges, explicit confirmation (-Force or interactive prompt),
    mandatory SHA-256 verification (unless -SkipChecksum is passed), and an automatic pre-restore
    safety backup before modifying the target database. Leaves the Windows service stopped if
    restoration or Django verification fails.
.PARAMETER BackupFile
    Full path to the .dump or .sqlite3.zip backup archive.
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
    [switch]$Force,
    [switch]$SkipChecksum,
    [switch]$SkipPreRestoreBackup,
    [switch]$AllowSqlite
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

function Find-PostgresBinary {
    param([string]$BinaryName)
    $cmd = Get-Command $BinaryName -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    $pgRoots = Get-ChildItem -Path 'C:\Program Files\PostgreSQL' -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending
    foreach ($dir in $pgRoots) {
        $candidate = Join-Path $dir.FullName "bin\$BinaryName"
        if (Test-Path $candidate) {
            return $candidate
        }
    }
    throw "$BinaryName was not found on PATH or under C:\Program Files\PostgreSQL\*\bin."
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
    throw "Required environment file not found at '$EnvFile'. Refusing to restore without explicit database configuration."
}

$EnvMap = Import-DotEnv -Path $EnvFile
if (-not $EnvMap.ContainsKey('DB_ENGINE') -or -not $EnvMap['DB_ENGINE']) {
    throw "DB_ENGINE is missing or empty in '$EnvFile'."
}
$DbEngine = $EnvMap['DB_ENGINE'].ToLowerInvariant()

if ($DbEngine -eq 'sqlite3' -and -not $AllowSqlite) {
    throw "DB_ENGINE is set to 'sqlite3' in '$EnvFile'. Pass -AllowSqlite explicitly for SQLite restores."
}

if (-not $Force) {
    if (-not [Environment]::UserInteractive) {
        throw 'Restore aborted: explicit confirmation is required. Re-run with -Force in non-interactive sessions.'
    }
    $targetLabel = if ($DbEngine -eq 'postgresql') { "$($EnvMap['DB_NAME'])@$($EnvMap['DB_HOST'])" } else { $EnvMap['DB_NAME'] }
    $reply = Read-Host "WARNING: This will overwrite database '$targetLabel' from '$BackupFile'. Type RESTORE to proceed"
    if ($reply -cne 'RESTORE') {
        throw 'Restore cancelled by operator.'
    }
}

$PythonExe = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$ManagePy = Join-Path $ProjectRoot 'manage.py'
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
    if ($DbEngine -eq 'sqlite3') {
        $backupArgs['AllowSqlite'] = $true
    }
    & $BackupScript @backupArgs
    if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) {
        throw "Pre-restore safety backup failed (exit $LASTEXITCODE). Service '$ServiceName' remains stopped."
    }
}

$restoreSucceeded = $false
try {
    if ($DbEngine -eq 'postgresql') {
        $DbName = if ($EnvMap['DB_NAME']) { $EnvMap['DB_NAME'] } else { throw 'DB_NAME is required in .env for PostgreSQL restore.' }
        $DbUser = if ($EnvMap['DB_USER']) { $EnvMap['DB_USER'] } else { throw 'DB_USER is required in .env for PostgreSQL restore.' }
        $DbPassword = if ($EnvMap['DB_PASSWORD']) { $EnvMap['DB_PASSWORD'] } else { throw 'DB_PASSWORD is required in .env for PostgreSQL restore.' }
        $DbHost = if ($EnvMap['DB_HOST']) { $EnvMap['DB_HOST'] } else { '127.0.0.1' }
        $DbPort = if ($EnvMap['DB_PORT']) { $EnvMap['DB_PORT'] } else { '5432' }

        $PgRestore = Find-PostgresBinary -BinaryName 'pg_restore.exe'
        $env:PGPASSWORD = $DbPassword
        try {
            & $PgRestore `
                "--host=$DbHost" `
                "--port=$DbPort" `
                "--username=$DbUser" `
                "--dbname=$DbName" `
                '--clean' `
                '--if-exists' `
                '--no-owner' `
                '--single-transaction' `
                '--exit-on-error' `
                $BackupFile
            if ($LASTEXITCODE -ne 0) {
                throw "pg_restore.exe failed with exit code $LASTEXITCODE."
            }
        }
        finally {
            Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
        }
    }
    elseif ($DbEngine -eq 'sqlite3') {
        if (-not (Test-Path $PythonExe)) {
            throw "Virtual environment Python not found at '$PythonExe'."
        }
        $DbRel = if ($EnvMap['DB_NAME']) { $EnvMap['DB_NAME'] } else { 'db.sqlite3' }
        $SqlitePath = if ([System.IO.Path]::IsPathRooted($DbRel)) { $DbRel } else { Join-Path $ProjectRoot $DbRel }
        $TempDir = Join-Path $env:TEMP ("edl_restore_" + [Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $TempDir | Out-Null
        try {
            if ($BackupFile.EndsWith('.zip')) {
                Expand-Archive -Path $BackupFile -DestinationPath $TempDir -Force
                $Extracted = Get-ChildItem -Path $TempDir -File | Select-Object -First 1
                if (-not $Extracted) {
                    throw "Backup archive '$BackupFile' contained no files."
                }
                $CandidateDb = $Extracted.FullName
            }
            else {
                $CandidateDb = $BackupFile
            }
            & $PythonExe -c "import sqlite3, sys; c=sqlite3.connect(sys.argv[1]); r=c.execute('PRAGMA integrity_check;').fetchone()[0]; c.close(); sys.exit(0 if r=='ok' else 1)" $CandidateDb
            if ($LASTEXITCODE -ne 0) {
                throw 'SQLite integrity_check failed on backup file.'
            }
            Copy-Item -Path $CandidateDb -Destination $SqlitePath -Force
        }
        finally {
            Remove-Item -Path $TempDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    else {
        throw "Unsupported DB_ENGINE '$DbEngine' in '$EnvFile'."
    }

    if (-not (Test-Path $PythonExe)) {
        throw "Virtual environment Python not found at '$PythonExe' for post-restore Django verification."
    }

    Push-Location $ProjectRoot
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
    Write-Host "Database restore and verification completed successfully from '$BackupFile'." -ForegroundColor Green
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
