[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$installDir = 'F:\AI\Toolbox\Apps\OpenDesign'
$dataDir = 'F:\AI\AgentStack\opendesign\agentstack\data'
$entry = Join-Path $installDir 'resources\app\prebundled\daemon\daemon-cli.mjs'
if (-not (Test-Path -LiteralPath $entry)) { throw 'Installare prima OpenDesign.' }
if (Get-NetTCPConnection -LocalPort 7456 -State Listen -ErrorAction SilentlyContinue) {
    throw 'Porta7456 gia occupata: verificare il processo esistente, senza duplicarlo.'
}
New-Item -ItemType Directory -Path $dataDir -Force | Out-Null
$prefsPath = Join-Path $dataDir 'app-config.json'
$prefs = if(Test-Path -LiteralPath $prefsPath) {
    Copy-Item -LiteralPath $prefsPath -Destination ($prefsPath+'.backup-'+(Get-Date -Format yyyyMMdd-HHmmss))
    Get-Content -LiteralPath $prefsPath -Raw | ConvertFrom-Json
} else { [pscustomobject]@{} }
$prefs | Add-Member -NotePropertyName telemetry -NotePropertyValue ([pscustomobject]@{metrics=$false; content=$false}) -Force
[IO.File]::WriteAllText($prefsPath, ($prefs|ConvertTo-Json -Depth 30), [Text.UTF8Encoding]::new($false))
$settings = @{
    ELECTRON_RUN_AS_NODE='1'; OD_DATA_DIR=$dataDir; OD_INSTALLATION_DIR='F:\AI\AgentStack\opendesign\installation'
    OD_RESOURCE_ROOT='F:\AI\Toolbox\Apps\OpenDesign\resources\open-design'
    OD_BIND_HOST='127.0.0.1'; OD_PORT='7456'; OPEN_DESIGN_VELA_TELEMETRY='0'
}
$previous = @{}
foreach($name in $settings.Keys) {
    $previous[$name]=[Environment]::GetEnvironmentVariable($name,'Process')
    [Environment]::SetEnvironmentVariable($name,$settings[$name],'Process')
}
try {
    $stamp=Get-Date -Format yyyyMMdd-HHmmss
    $process=Start-Process -FilePath (Join-Path $installDir 'Open Design.exe') -ArgumentList @($entry,'--host','127.0.0.1','--port','7456','--no-open') -WorkingDirectory $installDir -WindowStyle Hidden -PassThru -RedirectStandardOutput "F:\AI\AgentStack\logs\opendesign-$stamp.stdout.log" -RedirectStandardError "F:\AI\AgentStack\logs\opendesign-$stamp.stderr.log"
    [pscustomobject]@{pid=$process.Id; dataDir=$dataDir; logStamp=$stamp; verified=$false}
} finally {
    foreach($name in $settings.Keys) { [Environment]::SetEnvironmentVariable($name,$previous[$name],'Process') }
}
