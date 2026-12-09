import { spawn } from 'node:child_process';

// A fixed registry of file tools; no shell, task delegation or code interpreter.
// Approval requests still go through ACPX's canonical path policy.
const child = spawn(process.execPath, [
  'F:/AI/Toolbox/Apps/npm-agents/node_modules/@qwen-code/qwen-code/cli.js',
  '--acp', '--approval-mode', 'default', '--core-tools', 'read_file,write_file,edit',
], { stdio: 'inherit', windowsHide: true, env: process.env });
child.once('error', error => { console.error(error.message); process.exit(1); });
child.once('exit', code => process.exit(code ?? 1));
for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => child.kill(signal));
