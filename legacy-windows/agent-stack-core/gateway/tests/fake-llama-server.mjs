import { createServer } from "node:http";
import { appendFileSync } from "node:fs";
import { spawn } from "node:child_process";

if (process.env.FAKE_LAUNCHER === '1') {
  const child = spawn(process.execPath, process.argv.slice(1), {
    env: { ...process.env, FAKE_LAUNCHER: '0' }, stdio: 'inherit', windowsHide: true,
  });
  child.once('exit', code => process.exit(code ?? 1));
  for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => child.kill(signal));
  await new Promise(() => {});
}

const value = (name, fallback) => {
  const index = process.argv.indexOf(name);
  return index >= 0 ? process.argv[index + 1] : fallback;
};
const port = Number(value("--port", "0"));
const host = value("--host", "127.0.0.1");
const alias = value("--alias", "fake");
const events = process.env.FAKE_EVENTS;
const record = (event) => { if (events) appendFileSync(events, `${event} ${alias}\n`); };
const readyAt = Date.now() + Number(process.env.FAKE_READY_DELAY_MS ?? 0);
record(`pid ${process.pid}`);

const server = createServer(async (req, res) => {
  if (req.url === "/health") {
    res.writeHead(Date.now() < readyAt ? 503 : 200, { "content-type": "application/json" });
    return res.end('{"status":"ok"}');
  }
  if (req.url === "/v1/models") {
    res.writeHead(200, { "content-type": "application/json" });
    return res.end(JSON.stringify({ data: [{ id: alias }] }));
  }
  if (["/v1/chat/completions", "/v1/toolbox/run"].includes(req.url) && req.method === "POST") {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks).toString("utf8"));
    if (body.model !== alias) {
      res.writeHead(400, { "content-type": "application/json" });
      return res.end(JSON.stringify({ error: { message: `Expected model ${alias}, got ${body.model}` } }));
    }
    if (body.fake_delay) await new Promise(r => setTimeout(r, body.fake_delay));
    if (process.env.FAKE_REJECT_GRAMMAR === "1" && body.response_format) {
      res.writeHead(400, { "content-type": "application/json" });
      return res.end('{"error":{"message":"Failed to initialize samplers: failed to parse grammar"}}');
    }
    res.writeHead(200, { "content-type": "application/json" });
    return res.end(JSON.stringify({ model: alias, choices: [{ message: { role: "assistant", content: `ok:${alias}` } }] }));
  }
  res.writeHead(404).end();
});
server.listen(port, host, () => record("start"));
const stop = () => server.close(() => { record("stop"); process.exit(0); });
process.once("SIGTERM", stop);
process.once("SIGINT", stop);
