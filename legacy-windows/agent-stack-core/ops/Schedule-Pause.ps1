[CmdletBinding()]
param(
    [int]$MinutesFromNow = 40
)
$ErrorActionPreference = 'Stop'

$root = Split-Path $PSScriptRoot -Parent
$recoveryDir = Join-Path $root 'recovery-2026-09-03'
$gatewayHeaders = @{ Authorization = 'Bearer EXAMPLE_LOCAL_KEY' }
$tokenFile = 'F:\AI\AgentStack\state\openclaw-gateway.token'

Add-Type -Name Win32Ctrl -Namespace AgentStack -MemberDefinition @'
[DllImport("kernel32.dll", SetLastError = true)]
public static extern bool AttachConsole(uint dwProcessId);
[DllImport("kernel32.dll", SetLastError = true)]
public static extern bool FreeConsole();
[DllImport("kernel32.dll", SetLastError = true)]
public static extern bool GenerateConsoleCtrlEvent(uint dwCtrlEvent, uint dwProcessGroupId);
[DllImport("kernel32.dll")]
public static extern bool SetConsoleCtrlHandler(System.IntPtr HandlerRoutine, bool Add);
'@

# Invia lo stesso segnale di un vero Ctrl+C solo alla console del processo indicato,
# senza toccare la console dello script (nessun kill: e' lo stesso arresto pulito gia' usato manualmente).
function Send-CtrlC {
    param([Parameter(Mandatory)][int]$TargetPid)
    [AgentStack.Win32Ctrl]::FreeConsole() | Out-Null
    if (-not [AgentStack.Win32Ctrl]::AttachConsole([uint32]$TargetPid)) { return $false }
    [AgentStack.Win32Ctrl]::SetConsoleCtrlHandler([IntPtr]::Zero, $true) | Out-Null
    $sent = [AgentStack.Win32Ctrl]::GenerateConsoleCtrlEvent(0, 0)
    Start-Sleep -Milliseconds 300
    [AgentStack.Win32Ctrl]::FreeConsole() | Out-Null
    [AgentStack.Win32Ctrl]::AttachConsole(0xFFFFFFFF) | Out-Null
    return $sent
}

function Wait-ProcessExit {
    param([Parameter(Mandatory)][int]$TargetPid, [int]$TimeoutSeconds = 20)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline -and (Get-Process -Id $TargetPid -ErrorAction SilentlyContinue)) {
        Start-Sleep -Milliseconds 500
    }
    return -not (Get-Process -Id $TargetPid -ErrorAction SilentlyContinue)
}

$deadline = (Get-Date).AddMinutes($MinutesFromNow)
Write-Host "Watchdog avviato. Pausa programmata alle $($deadline.ToString('HH:mm:ss')) (tra $MinutesFromNow minuti)."
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 60
}

Write-Host 'Tempo scaduto. Raccolgo lo stato reale prima di fermare tutto.'

try { $health = Invoke-RestMethod 'http://127.0.0.1:18000/health' -Headers $gatewayHeaders -TimeoutSec 5 } catch { $health = $null }
try { $models = Invoke-RestMethod 'http://127.0.0.1:18000/v1/models' -Headers $gatewayHeaders -TimeoutSec 5 } catch { $models = $null }
$openclawStatus = $null
if (Test-Path -LiteralPath $tokenFile) {
    $token = Get-Content -LiteralPath $tokenFile -Raw
    try { $openclawStatus = (& openclaw gateway status --token $token 2>&1 | Out-String).Trim() } catch { $openclawStatus = "errore: $($_.Exception.Message)" }
}
$disk = Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Name -in @('C', 'D') } |
    ForEach-Object { "$($_.Name): $([math]::Round($_.Free / 1GB, 2)) GiB liberi" }
$opencodeProcess = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -eq 'opencode.exe' -and $_.CommandLine -match 'qwen-35b-agent' -and $_.CommandLine -match '--auto' } |
    Select-Object -First 1

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$watchdogFile = Join-Path $recoveryDir "WATCHDOG-$stamp.md"
@"
# Pausa programmata - $((Get-Date).ToString('yyyy-MM-dd HH:mm:ss'))

Scritto automaticamente da ops\Schedule-Pause.ps1, non dall'agente in sessione.
Tenuto separato da RECUPERO.md per non rischiare una collisione con una scrittura in corso dell'agente.
Codex dovrebbe riprendere verso le 05:16; verificare comunque lo stato reale alla ripresa.

- Model Gateway health: $(if ($health) { $health | ConvertTo-Json -Compress } else { 'non raggiungibile' })
- Modelli pubblicati: $(if ($models) { ($models.data.id) -join ', ' } else { 'non disponibile' })
- OpenClaw gateway status: $(if ($openclawStatus) { $openclawStatus } else { 'non verificato (token assente o comando fallito)' })
- Spazio disco: $($disk -join '; ')
- PID OpenCode (--auto, qwen-35b-agent): $(if ($opencodeProcess) { $opencodeProcess.ProcessId } else { 'non trovato' })
"@ | Set-Content -LiteralPath $watchdogFile -Encoding utf8

Write-Host "Stato reale scritto in $watchdogFile"

if ($opencodeProcess) {
    Write-Host "Invio Ctrl+C a OpenCode (PID $($opencodeProcess.ProcessId))..."
    Send-CtrlC -TargetPid $opencodeProcess.ProcessId | Out-Null
    if (-not (Wait-ProcessExit -TargetPid $opencodeProcess.ProcessId -TimeoutSeconds 10)) {
        Send-CtrlC -TargetPid $opencodeProcess.ProcessId | Out-Null
        Wait-ProcessExit -TargetPid $opencodeProcess.ProcessId -TimeoutSeconds 15 | Out-Null
    }
    if (Get-Process -Id $opencodeProcess.ProcessId -ErrorAction SilentlyContinue) {
        Write-Warning 'OpenCode non si e chiuso da solo: non viene forzato. Chiudi la finestra a mano quando vuoi.'
    } else {
        Write-Host 'OpenCode chiuso.'
    }
} else {
    Write-Host 'Nessuna sessione OpenCode (--auto, qwen-35b-agent) trovata: nulla da fermare li.'
}

Write-Host 'Fermo Model Gateway + OpenClaw + OpenDesign tramite ops\Stop-Stack.ps1 (si rifiuta da solo se ci sono lavori attivi)...'
try {
    & (Join-Path $PSScriptRoot 'Stop-Stack.ps1')
    Write-Host 'Stack fermato.'
} catch {
    Write-Warning "Stop-Stack.ps1 non ha fermato lo stack: $($_.Exception.Message)"
    Write-Warning 'Non viene forzato nulla: se serve fermarlo comunque, controllalo a mano.'
}

Write-Host 'Fatto.'
