[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$python = 'F:\Dev\Python Envs\AgentStack\scrapling\Scripts\python.exe'
$server = (Join-Path $PSScriptRoot 'project_workflow_scoped.py').Replace('\', '/')
$qwen = Get-Content (Join-Path $env:USERPROFILE '.qwen\settings.json') -Raw | ConvertFrom-Json
$openCode = Get-Content (Join-Path $env:USERPROFILE '.config\opencode\opencode.json') -Raw | ConvertFrom-Json
$hermes = Get-Content 'F:\AI\Toolbox\Apps\Hermes\config.yaml' -Raw
if ($qwen.mcpServers.project_workflow.command -ne $python -or $qwen.mcpServers.project_workflow.args[-1] -ne $server) { throw 'Qwen Code: project_workflow non valido.' }
if ($openCode.mcp.project_workflow.command[0] -ne $python -or $openCode.mcp.project_workflow.command[-1] -ne $server -or -not $openCode.mcp.project_workflow.enabled) { throw 'OpenCode: project_workflow non valido.' }
if ($hermes -notmatch '(?ms)^  project_workflow:\s*.*?start_project_workflow.*?get_project_workflow_status') { throw 'Hermes: project_workflow non valido.' }
& $python (Join-Path $PSScriptRoot 'test_project_workflow.py')
if ($LASTEXITCODE -ne 0) { throw 'Trasporto MCP project_workflow fallito.' }
'Project workflow adapters and scoped MCP transport: PASS'
