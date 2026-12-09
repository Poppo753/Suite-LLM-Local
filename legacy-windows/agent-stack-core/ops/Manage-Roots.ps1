[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('AddRead','RemoveRead','AddWrite','RemoveWrite','AddRag','RemoveRag','Show')]
    [string]$Operation,
    [string]$Path,
    [switch]$RestartStack
)

$ErrorActionPreference='Stop'
$project=Split-Path $PSScriptRoot -Parent
$policyPath=Join-Path $project 'security\workspace-policy.json'
$node='C:\Program Files\nodejs\node.exe'
$checker=Join-Path $project 'security\workspace-policy.mjs'

function Normalize-Root([string]$RawPath) {
    if([string]::IsNullOrWhiteSpace($RawPath)){throw 'Specificare -Path con una cartella esistente.'}
    $full=[IO.Path]::GetFullPath($RawPath)
    $item=Get-Item -LiteralPath $full -Force
    if(-not $item.PSIsContainer){throw 'La root deve essere una cartella.'}
    if($item.Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Non sono ammesse junction o symlink come root.'}
    if([IO.Path]::GetPathRoot($full).TrimEnd('\') -eq $full.TrimEnd('\')){throw 'Non e ammessa la radice del disco come root.'}
    return $item.FullName.TrimEnd('\')
}

function To-List($Value) { return @($Value | ForEach-Object {[string]$_}) }

$policy=Get-Content -LiteralPath $policyPath -Raw | ConvertFrom-Json
if($policy.schema -ne 2 -or $policy.allowCommands -ne $false){throw 'Policy non valida: nessuna modifica eseguita.'}
if($Operation -eq 'Show'){
    [pscustomobject]@{WriteRoots=To-List $policy.writeRoots;ReadRoots=To-List $policy.readRoots;RagRoots=To-List $policy.ragRoots}|Format-List
    exit 0
}
$root=Normalize-Root $Path
$kind=if($Operation -match 'Read'){'readRoots'}elseif($Operation -match 'Write'){'writeRoots'}else{'ragRoots'}
$values=To-List $policy.$kind
$exists=$values | Where-Object {[IO.Path]::GetFullPath($_).TrimEnd('\').Equals($root,[StringComparison]::OrdinalIgnoreCase)}
if($Operation.StartsWith('Add')){
    if(-not $exists){$policy.$kind=@($values)+$root}
}else{
    if(-not $exists){throw 'La root indicata non e registrata in questa categoria.'}
    $policy.$kind=@($values | Where-Object {-not [IO.Path]::GetFullPath($_).TrimEnd('\').Equals($root,[StringComparison]::OrdinalIgnoreCase)})
}
$stamp=Get-Date -Format 'yyyyMMdd-HHmmss'
$backup="$policyPath.backup-$stamp"
Copy-Item -LiteralPath $policyPath -Destination $backup -ErrorAction Stop
[IO.File]::WriteAllText($policyPath,($policy|ConvertTo-Json -Depth 10),[Text.UTF8Encoding]::new($false))
try {
    & $node $checker '--check-read-path' $root | Out-Null
    if($LASTEXITCODE){throw 'La nuova policy non supera la verifica di sicurezza.'}
} catch {
    Copy-Item -LiteralPath $backup -Destination $policyPath -Force
    throw "Modifica annullata e backup ripristinato: $($_.Exception.Message)"
}
"Policy aggiornata: $Operation $root"
"Backup: $backup"
if($RestartStack){
    & (Join-Path $PSScriptRoot 'Stop-Stack.ps1')
    & (Join-Path $PSScriptRoot 'Start-Stack.ps1')
} else {
    'Riavvia lo stack per applicare nuove RAG root al watcher: .\ops\Stop-Stack.ps1; .\ops\Start-Stack.ps1'
}
