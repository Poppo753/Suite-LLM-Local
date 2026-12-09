[CmdletBinding()]
param(
 [ValidatePattern('^/acp (doctor|spawn hermes --mode oneshot --thread off --cwd F:/AI/AgentStack/workspaces/handoff-e2e-20260901|steer --session [A-Za-z0-9:._-]+ Rispondi soltanto con: ACP-HERMES-OK)$')][string]$Message='/acp doctor',
 [string]$SessionKey='agent:main:recovery-specialists-20260903'
)
$ErrorActionPreference='Stop'
$node='C:\Program Files\nodejs\node.exe'
$cli='F:\AI\Toolbox\Apps\OpenClaw-2026.8.2\node_modules\openclaw\openclaw.mjs'
# Generic CLI chat.send has no operator.admin scope for spawn/steer. Use the
# already paired administrative TUI for mutations; do not weaken gateway auth.
$params=@{sessionKey=$SessionKey;message=$Message;idempotencyKey=[guid]::NewGuid().ToString()}|ConvertTo-Json -Compress
$sent=(& $node $cli gateway call chat.send --params $params --json --timeout 30000 | Out-String) | ConvertFrom-Json
if($LASTEXITCODE -ne 0){throw 'ACP control dispatch failed'}
for($attempt=0;$attempt -lt 8;$attempt++){
 $query=@{sessionKey=$SessionKey;limit=10}|ConvertTo-Json -Compress
 $history=(& $node $cli gateway call chat.history --params $query --json --timeout 30000 | Out-String) | ConvertFrom-Json
 if($LASTEXITCODE -ne 0){throw 'History retrieval failed'}
 $answer=$history.messages | Where-Object { $_.role -eq 'assistant' -and $_.idempotencyKey -eq $sent.runId } | Select-Object -Last 1
 if($answer){
  [pscustomobject]@{runId=$sent.runId;sessionKey=$SessionKey;text=(@($answer.content|Where-Object type -eq 'text'|ForEach-Object text)-join "`n")} | ConvertTo-Json
  return
 }
 Start-Sleep -Milliseconds 500
}
throw ('No control result yet; do not resend blindly. Inspect runId '+$sent.runId)
