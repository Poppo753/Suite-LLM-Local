import { spawn } from "node:child_process";
import { createPathBridge } from '../security/opencode-acp-path-bridge.mjs';

const executable = "D:\\AI\\Apps\\npm-agents\\node_modules\\opencode-ai\\bin\\opencode.exe";
const child = spawn(executable, ["acp", ...process.argv.slice(2)], {
  stdio: ["pipe", "pipe", "inherit"],
  windowsHide: true,
  env: {
    ...process.env,
    OPENCODE_CONFIG_CONTENT: JSON.stringify({
      permission: { '*': 'deny', read: 'ask', edit: 'ask', bash: 'deny', external_directory: 'deny', scrapling_read_web_page: 'allow', opendesign_search_design_resources: 'allow', opendesign_read_design_resource: 'allow',
        specialists_analyze_image: 'allow', specialists_analyze_video: 'allow', specialists_transcribe_audio: 'allow', specialists_align_audio: 'allow', specialists_parse_document: 'allow', specialists_synthesize_speech: 'allow', specialists_analyze_media: 'allow', specialists_respond_with_voice: 'allow' },
      agent: { title: { disable: true } },
      lsp: false,
      formatter: false,
    }),
  },
});

process.stdin.pipe(child.stdin);
const bridge = createPathBridge();
child.stdout.pipe(bridge).pipe(process.stdout);
bridge.once('error', error => { console.error(error.message); child.kill(); process.exitCode = 1; });

child.once("error", (error) => {
  console.error(error instanceof Error ? error.message : String(error));
  process.exit(1);
});

child.once("exit", (code, signal) => {
  if (signal) process.kill(process.pid, signal);
  else process.exit(code ?? 1);
});

for (const signal of ["SIGINT", "SIGTERM"]) {
  process.once(signal, () => child.kill(signal));
}
