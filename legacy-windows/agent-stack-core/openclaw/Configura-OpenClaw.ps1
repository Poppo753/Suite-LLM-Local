#requires -Version 5.1
[CmdletBinding()]
param([switch]$Apply)
$ErrorActionPreference = 'Stop'
$patch = Join-Path $PSScriptRoot 'openclaw-local-models.patch.json5'
$openclaw = Get-Command openclaw -ErrorAction SilentlyContinue
if (-not $openclaw) { throw 'OpenClaw non trovato nel PATH.' }

$headers = @{ Authorization = 'Bearer EXAMPLE_LOCAL_KEY' }
try {
    $health = Invoke-RestMethod -Uri 'http://127.0.0.1:18000/health' -Headers $headers -TimeoutSec 5
    $models = Invoke-RestMethod -Uri 'http://127.0.0.1:18000/v1/models' -Headers $headers -TimeoutSec 5
} catch {
    throw 'Il Model Gateway non risponde su 127.0.0.1:18000. Avvialo prima di configurare OpenClaw.'
}
$expected = @('qwen-4b-utility','qwen-9b-fast','qwen-35b-agent','qwen-27b-heavy')
$missing = @($expected | Where-Object { $_ -notin @($models.data.id) })
if ($missing.Count) { throw ('Modelli mancanti dal gateway: ' + ($missing -join ', ')) }
Write-Host "Gateway pronto; modello attivo: $($health.activeModel)"

$configPath = Join-Path $HOME '.openclaw\openclaw.json'
if (Test-Path -LiteralPath $configPath) {
    $backupDir = Join-Path $PSScriptRoot 'backups'
    New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $backup = Join-Path $backupDir "openclaw-$stamp.json"
    Copy-Item -LiteralPath $configPath -Destination $backup
    Write-Host "Backup: $backup"
} else {
    Write-Host 'Configurazione precedente assente: OpenClaw non era ancora inizializzato.'
}

Write-Host 'Validazione della patch senza scrittura...'
& $openclaw.Source config patch --file $patch --dry-run
if ($LASTEXITCODE -ne 0) { throw 'OpenClaw ha rifiutato la patch; nessuna modifica applicata.' }
if (-not $Apply) {
    Write-Host 'DRY RUN riuscito. Nessuna configurazione modificata. Rilancia con -Apply per applicare.'
    exit 0
}

& $openclaw.Source config patch --file $patch
if ($LASTEXITCODE -ne 0) { throw 'Applicazione patch OpenClaw fallita.' }
& $openclaw.Source config validate
if ($LASTEXITCODE -ne 0) { throw 'La configurazione scritta non supera openclaw config validate. Usa il backup indicato sopra.' }
Write-Host 'OpenClaw configurato. Modello predefinito: local-gateway/qwen-9b-fast; utility: qwen-4b-utility.'
