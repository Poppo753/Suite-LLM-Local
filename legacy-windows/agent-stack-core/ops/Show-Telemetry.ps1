#requires -Version 5.1
[CmdletBinding()]
param(
    [int]$Last = 20,
    [switch]$Follow
)

$ErrorActionPreference = 'Stop'
$root = 'F:\AI\AgentStack\logs\backends\telemetry'
$file = Get-ChildItem -LiteralPath $root -Filter 'gateway-*.jsonl' -File -ErrorAction Stop |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $file) { throw 'Nessun file di telemetria trovato: esegui prima una richiesta.' }

$render = {
    param([string]$line)
    if ([string]::IsNullOrWhiteSpace($line)) { return }
    $row = $line | ConvertFrom-Json
    $clock = ([datetime]$row.timestamp).ToLocalTime().ToString('HH:mm:ss')
    "[$clock] $($row.model) | $($row.endpoint) | coda=$($row.queueWaitMs)ms | pronto=$($row.modelReadyMs)ms | primo-byte=$($row.firstResponseByteMs)ms | E2E=$($row.e2eMs)ms | HTTP=$($row.status) | $($row.outcome) | client=$($row.client)"
}

if ($Follow) {
    Get-Content -LiteralPath $file.FullName -Tail 0 -Wait | ForEach-Object { & $render $_ }
} else {
    Get-Content -LiteralPath $file.FullName -Tail $Last | ForEach-Object { & $render $_ }
}
