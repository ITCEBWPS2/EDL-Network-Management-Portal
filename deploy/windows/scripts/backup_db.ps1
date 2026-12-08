<#
.SYNOPSIS
    Creates a verified, atomic database backup for EDL Network Management Portal on Windows.
.DESCRIPTION
    Reads <PROJECT_ROOT>\.env, performs an atomic PostgreSQL pg_dump custom backup (or SQLite
    online backup only when explicitly configured and -AllowSqlite is passed), writes a SHA-256
    checksum file, and prunes backups older than RetentionDays.
#>
[CmdletBinding()]
param(
    [string]$BackupDir = 'C:\Backups\edl-portal',
    [int]$RetentionDays = 14,
    [string]$ProjectRoot = '',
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

if (-not $ProjectRoot) {
    $ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
}

$EnvFile = Join-Path $ProjectRoot '.env'
if (-not (Test-Path $EnvFile)) {
    throw "Required environment file not found at '$EnvFile'. Refusing to guess database settings."
}
$EnvMap = Import-DotEnv -Path $EnvFile

if (-not $EnvMap.ContainsKey('DB_ENGINE') -or -not $EnvMap['DB_ENGINE']) {
    throw "DB_ENGINE is missing or empty in '$EnvFile'. Configure DB_ENGINE=postgresql for production backups."
}
$DbEngine = $EnvMap['DB_ENGINE'].ToLowerInvariant()

if (-not (Test-Path $BackupDir)) {
    New-Item -ItemType Directory -Path $BackupDir | Out-Null
}

$Timestamp = (Get-Date).ToString('yyyyMMdd_HHmmss')

if ($DbEngine -eq 'postgresql') {
    $DbName = if ($EnvMap['DB_NAME']) { $EnvMap['DB_NAME'] } else { throw 'DB_NAME is required in .env for PostgreSQL backups.' }
    $DbUser = if ($EnvMap['DB_USER']) { $EnvMap['DB_USER'] } else { throw 'DB_USER is required in .env for PostgreSQL backups.' }
    $DbPassword = if ($EnvMap['DB_PASSWORD']) { $EnvMap['DB_PASSWORD'] } else { throw 'DB_PASSWORD is required in .env for PostgreSQL backups.' }
    $DbHost = if ($EnvMap['DB_HOST']) { $EnvMap['DB_HOST'] } else { '127.0.0.1' }
    $DbPort = if ($EnvMap['DB_PORT']) { $EnvMap['DB_PORT'] } else { '5432' }

    $PgDump = Find-PostgresBinary -BinaryName 'pg_dump.exe'
    $OutFile = Join-Path $BackupDir "edl_portal_${DbName}_${Timestamp}.dump"
    $TempOut = "${OutFile}.tmp"

    $env:PGPASSWORD = $DbPassword
    try {
        & $PgDump `
            "--host=$DbHost" `
            "--port=$DbPort" `
            "--username=$DbUser" `
            '--format=custom' `
            '--compress=9' `
            '--no-owner' `
            "--file=$TempOut" `
            $DbName
        if ($LASTEXITCODE -ne 0) {
            throw "pg_dump.exe failed with exit code $LASTEXITCODE."
        }
        if (-not (Test-Path $TempOut) -or (Get-Item $TempOut).Length -le 0) {
            throw "pg_dump.exe produced an empty backup file '$TempOut'."
        }
        Move-Item -Path $TempOut -Destination $OutFile -Force
    }
    finally {
        Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
        if (Test-Path $TempOut) {
            Remove-Item -Path $TempOut -Force -ErrorAction SilentlyContinue
        }
    }
}
elseif ($DbEngine -eq 'sqlite3') {
    if (-not $AllowSqlite) {
        throw "DB_ENGINE is set to 'sqlite3' in '$EnvFile'. Production Windows backups require PostgreSQL; pass -AllowSqlite only for explicit SQLite backups."
    }
    $PythonExe = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path $PythonExe)) {
        throw "Virtual environment Python not found at '$PythonExe'."
    }
    $DbRel = if ($EnvMap['DB_NAME']) { $EnvMap['DB_NAME'] } else { 'db.sqlite3' }
    $SqlitePath = if ([System.IO.Path]::IsPathRooted($DbRel)) { $DbRel } else { Join-Path $ProjectRoot $DbRel }
    if (-not (Test-Path $SqlitePath)) {
        throw "SQLite database not found at '$SqlitePath'."
    }
    $RawOut = Join-Path $BackupDir "edl_portal_sqlite_${Timestamp}.sqlite3"
    $OutFile = "${RawOut}.zip"
    $TempZip = "${OutFile}.tmp"
    try {
        & $PythonExe -c "import sqlite3, sys; src=sqlite3.connect(sys.argv[1]); dst=sqlite3.connect(sys.argv[2]); src.backup(dst); dst.close(); src.close()" $SqlitePath $RawOut
        if ($LASTEXITCODE -ne 0) {
            throw "SQLite online backup failed with exit code $LASTEXITCODE."
        }
        Compress-Archive -Path $RawOut -DestinationPath $TempZip -CompressionLevel Optimal
        if (-not (Test-Path $TempZip) -or (Get-Item $TempZip).Length -le 0) {
            throw "Compressed SQLite backup '$TempZip' is empty."
        }
        Move-Item -Path $TempZip -Destination $OutFile -Force
    }
    finally {
        Remove-Item $RawOut -Force -ErrorAction SilentlyContinue
        Remove-Item $TempZip -Force -ErrorAction SilentlyContinue
    }
}
else {
    throw "Unsupported DB_ENGINE '$DbEngine' in '$EnvFile'."
}

$Hash = (Get-FileHash -Path $OutFile -Algorithm SHA256).Hash.ToLowerInvariant()
$HashFile = "${OutFile}.sha256"
$TempHash = "${HashFile}.tmp"
Set-Content -Path $TempHash -Value "$Hash  $([System.IO.Path]::GetFileName($OutFile))" -Encoding ASCII
Move-Item -Path $TempHash -Destination $HashFile -Force

$Cutoff = (Get-Date).AddDays(-$RetentionDays)
Get-ChildItem -Path $BackupDir -File | Where-Object {
    ($_.Name -like 'edl_portal_*.dump*' -or $_.Name -like 'edl_portal_*.sqlite3.zip*') -and $_.LastWriteTime -lt $Cutoff
} | Remove-Item -Force

Write-Host "Backup completed successfully: $OutFile" -ForegroundColor Green
