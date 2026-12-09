<#
.SYNOPSIS
    Creates a verified, atomic MongoDB Atlas backup for EDL Network Management Portal on Windows.
.DESCRIPTION
    Reads MONGODB_URI and MONGODB_DB_NAME from <PROJECT_ROOT>\.env, performs an atomic
    mongodump gzipped archive backup to a temporary file before renaming, writes a SHA-256
    checksum file, and prunes backups older than RetentionDays. Never prints MONGODB_URI.
#>
[CmdletBinding()]
param(
    [string]$BackupDir = 'C:\Backups\edl-portal',
    [int]$RetentionDays = 14,
    [string]$ProjectRoot = '',
    [string]$MongodumpPath = ''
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

if (-not $ProjectRoot) {
    $ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
}

$EnvFile = Join-Path $ProjectRoot '.env'
if (-not (Test-Path $EnvFile)) {
    throw "Required environment file not found at '$EnvFile'. Refusing to guess MongoDB settings."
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

if (-not (Test-Path $BackupDir)) {
    New-Item -ItemType Directory -Path $BackupDir | Out-Null
}

$Mongodump = Find-MongoToolBinary -BinaryName 'mongodump.exe' -ExplicitPath $MongodumpPath
$Timestamp = (Get-Date).ToString('yyyyMMdd_HHmmss')
$OutFile = Join-Path $BackupDir "edl_portal_${DbName}_${Timestamp}.archive.gz"
$TempOut = "${OutFile}.tmp"

try {
    & $Mongodump `
        "--uri=$MongoUri" `
        "--db=$DbName" `
        "--archive=$TempOut" `
        '--gzip'
    if ($LASTEXITCODE -ne 0) {
        throw "mongodump.exe failed with exit code $LASTEXITCODE."
    }
    if (-not (Test-Path $TempOut) -or (Get-Item $TempOut).Length -le 0) {
        throw "mongodump.exe produced an empty archive '$TempOut'."
    }
    Move-Item -Path $TempOut -Destination $OutFile -Force
}
finally {
    if (Test-Path $TempOut) {
        Remove-Item -Path $TempOut -Force -ErrorAction SilentlyContinue
    }
}

$Hash = (Get-FileHash -Path $OutFile -Algorithm SHA256).Hash.ToLowerInvariant()
$HashFile = "${OutFile}.sha256"
$TempHash = "${HashFile}.tmp"
Set-Content -Path $TempHash -Value "$Hash  $([System.IO.Path]::GetFileName($OutFile))" -Encoding ASCII
Move-Item -Path $TempHash -Destination $HashFile -Force

$Cutoff = (Get-Date).AddDays(-$RetentionDays)
Get-ChildItem -Path $BackupDir -File | Where-Object {
    ($_.Name -like 'edl_portal_*.archive.gz*' -or $_.Name -like 'edl_portal_*.dump*') -and $_.LastWriteTime -lt $Cutoff
} | Remove-Item -Force

Write-Host "MongoDB Atlas backup completed successfully for database '$DbName': $OutFile" -ForegroundColor Green
