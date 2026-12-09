import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const child = spawn('D:/AI/Apps/Hermes/hermes-agent/venv/Scripts/python.exe', ['-B', '-c', `
import sys, os
sys.path.insert(0, r'D:\\AI\\Apps\\Hermes\\hermes-agent')
from tools.file_tools import read_file_tool
print(read_file_tool('F:/AI/AgentStack/workspaces/handoff-e2e-20260901/01-opencode-context.md'), flush=True)
`], { windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'],
  env: { ...process.env, HERMES_HOME: 'D:/AI/Apps/Hermes', HERMES_GIT_BASH_PATH: 'C:/Program Files/Git/bin/bash.exe',
    TERMINAL_CWD: 'F:/AI/AgentStack/workspaces/handoff-e2e-20260901',
    AGENTSTACK_FILE_GUARD: fileURLToPath(new URL('./hermes-file-guard.py', import.meta.url)),
  },
});
let output = '', diagnostic = '';
child.stdout.on('data', data => { output += data; });
child.stderr.on('data', data => { diagnostic += data; });
// Deliberately keep stdin OPEN, as an ACP stdio transport does.
const timeout = setTimeout(() => {
  console.error('Read failed with open stdin: terminating only this test process tree');
  spawn('C:/Windows/System32/taskkill.exe', ['/PID', String(child.pid), '/T', '/F'], {windowsHide: true, stdio: 'ignore'});
}, 20000);
child.once('error', error => { clearTimeout(timeout); throw error; });
child.once('close', code => {
  clearTimeout(timeout);
  assert.equal(code, 0, diagnostic);
  assert.match(JSON.parse(output).content, /ORBITA-4729/);
  console.log('Hermes real read while ACP-like stdin stays open: PASS');
});
