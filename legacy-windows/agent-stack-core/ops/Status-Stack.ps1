[CmdletBinding()]
param([ValidateRange(0,300)][int]$WaitSeconds=0)
$ErrorActionPreference='Stop'
$deadline=(Get-Date).AddSeconds($WaitSeconds)
do {
    $health=$null
    try {$health=Invoke-RestMethod 'http://127.0.0.1:18000/health' -Headers @{Authorization='Bearer EXAMPLE_LOCAL_KEY'} -TimeoutSec 3}catch{}
    $oc=[bool](Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort 18789 -State Listen -ErrorAction SilentlyContinue)
    $od=[bool](Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort 7456 -State Listen -ErrorAction SilentlyContinue)
    if($health.status -eq 'ok' -and $oc -and $od){break}
    if((Get-Date) -ge $deadline){break}
    Start-Sleep -Seconds 2
}while($true)
$statePath='F:\AI\AgentStack\state\operations\stack.json'
$state=if(Test-Path -LiteralPath $statePath){Get-Content -LiteralPath $statePath -Raw|ConvertFrom-Json}else{$null}
$ragLauncher=$state.services.'rag-indexer'.launcher_pid
$rag=[bool](Get-Process -Id $ragLauncher -ErrorAction SilentlyContinue)
[pscustomobject]@{ModelGateway=if($health){$health.status}else{'OFF'};OpenClawPort=$oc;OpenDesignPort=$od;RagIndexer=$rag;ActiveModel=$health.activeModel;QueueActive=$health.queueActive;QueueWaiting=$health.queueWaiting;SupervisorPid=$state.supervisor_pid;Paused=$state.paused;CFreeGiB=[math]::Round((Get-PSDrive C).Free/1GB,2);DFreeGiB=[math]::Round((Get-PSDrive D).Free/1GB,2)} | Format-List
if($health.status -ne 'ok' -or -not $oc -or -not $od -or -not $rag){throw 'Uno o piu servizi non disponibili; vedere i log in F:\AI\AgentStack\logs.'}
# Port checks do not replace an OpenClaw RPC or OpenDesign MCP test.
