# DART PIT 스키마 스냅샷 백업 스크립트
#
# Docker 컨테이너의 PostgreSQL에서 `dart` 스키마를 custom-format 덤프로 뜨고,
# SHA-256과 테이블별 행 수를 담은 manifest를 함께 남긴다. 리눅스(NAS)에서는
# 아래 명령을 같은 순서로 실행하면 된다.
#
#   docker exec OHLCV_DB pg_dump -U ohlcv -d autoresearch_dart \
#     --schema=dart --no-owner --no-privileges -Fc -f /tmp/dart.dump
#   docker cp OHLCV_DB:/tmp/dart.dump ./backups/dart/
#
# 사용 예:
#   pwsh scripts/backup_dart_db.ps1
#   pwsh scripts/backup_dart_db.ps1 -OutDir D:\backups\dart

[CmdletBinding()]
param(
    [string]$Container = "OHLCV_DB",
    [string]$Database = "autoresearch_dart",
    [string]$DbUser = "ohlcv",
    [string]$Schema = "dart",
    [string]$OutDir = "backups/dart"
)

$ErrorActionPreference = "Stop"

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$OutPath = if ([System.IO.Path]::IsPathRooted($OutDir)) {
    $OutDir
} else {
    Join-Path $RepoRoot $OutDir
}
New-Item -ItemType Directory -Force -Path $OutPath | Out-Null

$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$BaseName = "dart_${Schema}_${Stamp}"
$RemoteDump = "/tmp/${BaseName}.dump"
$LocalDump = Join-Path $OutPath "${BaseName}.dump"
$ManifestPath = Join-Path $OutPath "${BaseName}.manifest.json"
$TocPath = Join-Path $OutPath "${BaseName}.toc.txt"

Write-Host "== DART backup =="
Write-Host "container=$Container database=$Database schema=$Schema"
Write-Host "out=$OutPath"

$running = docker inspect -f "{{.State.Running}}" $Container
if ($running.Trim() -ne "true") {
    throw "container is not running: $Container"
}

try {
    docker exec $Container pg_dump -U $DbUser -d $Database `
        --schema=$Schema --no-owner --no-privileges -Fc -f $RemoteDump
    if ($LASTEXITCODE -ne 0) {
        throw "pg_dump failed with exit code $LASTEXITCODE"
    }

    docker exec $Container pg_restore --list $RemoteDump > $TocPath
    if ($LASTEXITCODE -ne 0) {
        throw "pg_restore --list failed with exit code $LASTEXITCODE"
    }

    docker cp "${Container}:${RemoteDump}" $LocalDump | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "docker cp failed with exit code $LASTEXITCODE"
    }
}
finally {
    docker exec $Container rm -f $RemoteDump 2>$null | Out-Null
}

$Tables = @(
    "corp_code",
    "filing",
    "pit_metric",
    "filing_event",
    "census_state",
    "collection_state",
    "api_call_log",
    "asfiled_document",
    "asfiled_metric",
    "schema_meta"
)

$Counts = [ordered]@{}
foreach ($Table in $Tables) {
    $Value = docker exec $Container psql -U $DbUser -d $Database -t -A `
        -c "SELECT count(*) FROM ${Schema}.${Table}"
    if ($LASTEXITCODE -ne 0) {
        throw "row count failed for ${Schema}.${Table}"
    }
    $Counts[$Table] = [int64]$Value.Trim()
}

$SchemaVersion = (docker exec $Container psql -U $DbUser -d $Database -t -A `
    -c "SELECT value FROM ${Schema}.schema_meta WHERE key = 'schema_version'").Trim()

$Hash = (Get-FileHash -Algorithm SHA256 -Path $LocalDump).Hash.ToLowerInvariant()
$Length = (Get-Item $LocalDump).Length
$Commit = ""
try {
    $Commit = (git -C $RepoRoot rev-parse --short HEAD).Trim()
}
catch {
    $Commit = "unknown"
}

$Manifest = [ordered]@{
    generated_at = (Get-Date).ToString("o")
    git_commit = $Commit
    container = $Container
    database = $Database
    schema = $Schema
    schema_version = $SchemaVersion
    dump_file = (Split-Path $LocalDump -Leaf)
    dump_bytes = $Length
    dump_sha256 = $Hash
    toc_file = (Split-Path $TocPath -Leaf)
    row_counts = $Counts
    restore_hint = "새 DB에 복원: docker cp <dump> ${Container}:/tmp/ && docker exec $Container pg_restore -U $DbUser -d <new_db> --no-owner /tmp/<dump>"
}

$Json = $Manifest | ConvertTo-Json -Depth 6
[System.IO.File]::WriteAllText($ManifestPath, $Json + "`n", [System.Text.UTF8Encoding]::new($false))

Write-Host "dump=$LocalDump"
Write-Host "bytes=$Length sha256=$Hash"
Write-Host "manifest=$ManifestPath"
Write-Host ("rows=" + (($Counts.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ","))
Write-Host "backup complete"
