[CmdletBinding()]
param([switch]$Disable)
$ErrorActionPreference='Stop'
$root='F:\Dev\Projects\LocalLLM\agent-stack-core'
$ops=Join-Path $root 'ops'
$key='HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$name='LocalAgentStackCore'
$backupDir='F:\AI\AgentStack\state\operations\backups'
$launcher=Join-Path $ops 'Start-Stack-Silent.vbs'
$shortcut=Join-Path ([Environment]::GetFolderPath('Startup')) "$name.lnk"
New-Item -ItemType Directory -Path $backupDir -Force|Out-Null
$previous=(Get-ItemProperty -LiteralPath $key -Name $name -ErrorAction SilentlyContinue).$name
[pscustomobject]@{name=$name;runValue=$previous;shortcut=$shortcut;launcher=$launcher;savedAt=(Get-Date).ToString('o')}|ConvertTo-Json|Set-Content -LiteralPath (Join-Path $backupDir ('autostart-'+(Get-Date -Format yyyyMMdd-HHmmss)+'.json')) -Encoding UTF8
if($Disable){
    if(Test-Path -LiteralPath $shortcut){Remove-Item -LiteralPath $shortcut -Force}
    if($null -ne $previous){Remove-ItemProperty -LiteralPath $key -Name $name}
    'Avvio automatico disabilitato. I servizi attuali non sono stati arrestati.'
    exit 0
}
$statePath='F:\AI\AgentStack\state\operations\manual-stability.json'
if(-not(Test-Path -LiteralPath $statePath)){throw 'Manca la verifica di stabilita manuale: avvio automatico non abilitato.'}
$proof=Get-Content -LiteralPath $statePath -Raw|ConvertFrom-Json
if(-not($proof.startStopPassed -and $proof.gatewayCrashRecoveryPassed -and $proof.noOrphanBackend)){throw 'Verifiche manuali incomplete.'}
$python='F:\Dev\Python Envs\AgentStack\asr\Scripts\python.exe'
$runtime=Join-Path $ops 'stack_runtime.py'
@"
' Silent user-logon launcher for LocalAgentStackCore. Do not start a second instance.
Option Explicit
Dim shell
Set shell = CreateObject("WScript.Shell")
shell.Run Chr(34) & "$python" & Chr(34) & " -B -u " & Chr(34) & "$runtime" & Chr(34), 0, False
"@ | Set-Content -LiteralPath $launcher -Encoding ascii
$shell=New-Object -ComObject WScript.Shell
$link=$shell.CreateShortcut($shortcut)
$link.TargetPath="$env:SystemRoot\System32\wscript.exe"
$link.Arguments='"'+$launcher+'"'
$link.WorkingDirectory=$root
$link.WindowStyle=7
$link.Description='Starts LocalAgentStackCore silently at user logon'
$link.Save()
if($null -ne $previous){Remove-ItemProperty -LiteralPath $key -Name $name}
'Avvio automatico configurato nella cartella Avvio del profilo Windows. Il launcher e invisibile e usa solo F:.'
