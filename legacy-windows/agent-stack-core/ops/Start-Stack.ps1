[CmdletBinding()]
param()
$ErrorActionPreference='Stop'
$stateDir='F:\AI\AgentStack\state\operations'
$statePath=Join-Path $stateDir 'stack.json'
if(Test-Path -LiteralPath $statePath){
    $state=Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
    $existing=Get-CimInstance Win32_Process -Filter "ProcessId=$($state.supervisor_pid)" -ErrorAction SilentlyContinue
    if($existing -and $existing.CommandLine -match 'ops[\\/]stack_runtime.py' -and $existing.CommandLine -notmatch '--child'){
        'Stack gia avviato. Usa Status-Stack.ps1 per verificarlo.';exit 0
    }
}
foreach($port in @(18000,18001,18002,18789,7456)){
    if(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue){throw "Porta $port occupata: non avvio duplicati. Controllare il servizio esistente."}
}
New-Item -ItemType Directory -Path $stateDir -Force | Out-Null
$stamp=Get-Date -Format yyyyMMdd-HHmmss
$logBase="F:\AI\AgentStack\logs\supervisor-$stamp"
$process=Start-Process -FilePath 'F:\Dev\Python Envs\AgentStack\asr\Scripts\python.exe' -ArgumentList @('-B','-u',(Join-Path $PSScriptRoot 'stack_runtime.py')) -WorkingDirectory (Split-Path $PSScriptRoot -Parent) -WindowStyle Hidden -RedirectStandardOutput "$logBase.stdout.log" -RedirectStandardError "$logBase.stderr.log" -PassThru
"Avvio richiesto (PID $($process.Id)). Controllo disponibilita; i modelli restano scarichi finche servono."
& (Join-Path $PSScriptRoot 'Status-Stack.ps1') -WaitSeconds 180
