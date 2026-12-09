[CmdletBinding()]
param()
$ErrorActionPreference='Stop'
$headers=@{Authorization='Bearer EXAMPLE_LOCAL_KEY'}
try{$health=Invoke-RestMethod 'http://127.0.0.1:18000/health' -Headers $headers -TimeoutSec 3}catch{$health=$null}
if($health -and ($health.queueActive -or $health.queueWaiting -gt 0)){throw 'Ci sono lavori attivi: cancellali o attendi prima di arrestare lo stack.'}
if($health){Invoke-RestMethod 'http://127.0.0.1:18000/admin/stop' -Method Post -Headers $headers -TimeoutSec 30|Out-Null}
$statePath='F:\AI\AgentStack\state\operations\stack.json'
if(-not(Test-Path -LiteralPath $statePath)){throw 'Nessun supervisore registrato; non termino servizi avviati manualmente.'}
$state=Get-Content -LiteralPath $statePath -Raw|ConvertFrom-Json
$owner=Get-CimInstance Win32_Process -Filter "ProcessId=$($state.supervisor_pid)" -ErrorAction SilentlyContinue
if(-not $owner -or $owner.CommandLine -notmatch 'ops[\\/]stack_runtime.py' -or $owner.CommandLine -match '--child'){throw 'Supervisore non identificato; nessun processo terminato.'}
[IO.File]::WriteAllText('F:\AI\AgentStack\state\operations\stop.request','Operator requested clean stop')
$deadline=(Get-Date).AddSeconds(40)
while((Get-Process -Id $state.supervisor_pid -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline){Start-Sleep -Milliseconds 500}
if(Get-Process -Id $state.supervisor_pid -ErrorAction SilentlyContinue){throw 'Arresto non concluso: consultare il log supervisore.'}
'Stack arrestato. Nessuna configurazione o peso cancellato.'
