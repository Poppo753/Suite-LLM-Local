import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const child = spawn('F:/AI/Toolbox/Apps/Hermes/hermes-agent/venv/Scripts/hermes.exe', ['acp'], {
  stdio: 'inherit', windowsHide: true,
  env: { ...process.env,
    HERMES_HOME: 'F:/AI/Toolbox/Apps/Hermes',
    HERMES_GIT_BASH_PATH: 'C:/Program Files/Git/bin/bash.exe',
    AGENTSTACK_FILE_GUARD: fileURLToPath(new URL('../security/hermes-file-guard.py', import.meta.url)),
  },
});
child.once('error', error => { console.error(error.message); process.exit(1); });
child.once('exit', code => process.exit(code ?? 1));
for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => child.kill(signal));
