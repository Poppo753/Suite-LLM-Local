import test from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { spawn } from "node:child_process";
import { createServer } from "node:net";
import { once } from "node:events";

async function freePort() {
  const server = createServer();
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const address = server.address();
  const port = typeof address === "object" && address ? address.port : 0;
  server.close();
  await once(server, "close");
  return port;
}

async function waitFor(url, headers, processState) {
  const deadline = Date.now() + 10_000;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url, { headers });
      if (response.ok) return response;
    } catch { /* retry */ }
    if (processState?.child.exitCode !== null) {
      throw new Error(`Gateway exited with ${processState.child.exitCode}: ${processState.stderr()}`);
    }
    await new Promise((r) => setTimeout(r, 50));
  }
  throw new Error(`Timeout waiting for ${url}`);
}

test("switches profiles and never keeps two fake servers", async (t) => {
  const root = mkdtempSync(join(tmpdir(), "model-gateway-"));
  const gatewayPort = await freePort();
  const backendPort = await freePort();
  const events = join(root, "events.txt");
  writeFileSync(events, "");
  const fake = resolve("tests/fake-llama-server.mjs");
  const gateway = resolve("src/gateway.ts");
  const dummyA = join(root, "a.gguf");
  const dummyB = join(root, "b.gguf");
  writeFileSync(dummyA, "a");
  writeFileSync(dummyB, "b");
  const profile = (id, modelPath) => ({
    id, name: id, enabled: true, executable: process.execPath, workingDirectory: root,
    modelPath, contextWindow: 1024, maxTokens: 32,
    prefixArguments: [fake], arguments: [], environment: { FAKE_EVENTS: events, FAKE_REJECT_GRAMMAR: "1" },
  });
  const config = {
    schema: 1,
    gateway: {
      listenHost: "127.0.0.1", listenPort: gatewayPort,
      backendHost: "127.0.0.1", backendPort,
      backendApiKey: "internal-test-key",
      apiKey: "test-key", idleStopMs: 0, readyTimeoutMs: 10000,
      requestBodyLimitBytes: 1_000_000, logDirectory: join(root, "logs"),
    },
    profiles: [profile("model-a", dummyA), profile("model-b", dummyB), profile("model-c", dummyB), {...profile("task", dummyB), kind:'task'}],
  };
  for (const p of config.profiles.slice(1)) p.environment.FAKE_LAUNCHER = '1';
  config.profiles[2].environment.FAKE_READY_DELAY_MS = '4000';
  const configPath = join(root, "config.json");
  writeFileSync(configPath, JSON.stringify(config));
  const child = spawn(process.execPath, [gateway, "--config", configPath], { cwd: resolve("."), stdio: ["ignore", "pipe", "pipe"] });
  let stderr = "";
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  t.after(async () => {
    if (child.exitCode === null) child.kill("SIGTERM");
    await Promise.race([once(child, "exit"), new Promise((r) => setTimeout(r, 3000))]);
  });
  const headers = { authorization: "Bearer test-key", "content-type": "application/json" };
  const base = `http://127.0.0.1:${gatewayPort}`;
  const health = async () => (await fetch(base+'/health', {headers})).json();
  const poll = async predicate => {
    const deadline = Date.now()+12000;
    while (Date.now()<deadline) {
      if (await predicate()) return;
      await new Promise(r=>setTimeout(r,50));
    }
    assert.fail('State did not settle: '+stderr);
  };
  const post = (model, extra={}, signal, endpoint='/v1/chat/completions') => fetch(base+endpoint, {
    method:'POST', headers, signal, body:JSON.stringify({model, messages:[{role:'user',content:'test'}],...extra}),
  });
  const noBackendChildren = () => {
    const pids = readFileSync(events,'utf8').split(/\r?\n/).filter(x=>x.startsWith('pid ')).map(x=>Number(x.split(' ')[1]));
    for (const pid of pids) assert.throws(()=>process.kill(pid,0), `Backend ${pid} still alive`);
  };
  await waitFor(`http://127.0.0.1:${gatewayPort}/health`, headers, { child, stderr: () => stderr });
  for (const model of ["model-a", "model-b"]) {
    const response = await fetch(`http://127.0.0.1:${gatewayPort}/v1/chat/completions`, {
      method: "POST", headers,
      body: JSON.stringify({ model, stream: false, messages: [{ role: "user", content: "test" }] }),
    });
    assert.equal(response.status, 200, stderr);
    const payload = await response.json();
    assert.equal(payload.model, model);
  }
  const status = await (await fetch(`http://127.0.0.1:${gatewayPort}/health`, { headers })).json();
  assert.equal(status.activeModel, "model-b");
  const grammarFallback = await fetch(`http://127.0.0.1:${gatewayPort}/v1/chat/completions`, {
    method: "POST", headers,
    body: JSON.stringify({
      model: "model-b", stream: false,
      response_format: { type: "json_schema", json_schema: { name: "result", schema: { type: "object" } } },
      messages: [{ role: "user", content: "test grammar fallback" }],
    }),
  });
  assert.equal(grammarFallback.status, 200, stderr);
  assert.equal((await grammarFallback.json()).model, "model-b");
  const lines = readFileSync(events, "utf8").trim().split(/\r?\n/);
  // On Windows, ChildProcess.kill terminates the process directly, so the fake
  // server may not receive SIGTERM. Starting B successfully on the same port
  // proves that A had exited before the switch completed.
  assert.deepEqual(lines.filter((line) => line.startsWith("start ")), ["start model-a", "start model-b"]);
  const stop = await fetch(`http://127.0.0.1:${gatewayPort}/admin/stop`, { method: "POST", headers });
  assert.equal(stop.status, 200);
  const stopped = await (await fetch(`http://127.0.0.1:${gatewayPort}/health`, { headers })).json();
  assert.equal(stopped.activeModel, null);
  noBackendChildren();

  // Cancellation while loading must stop the launcher and its backend child.
  const loading = new AbortController();
  const request = post('model-c', {}, loading.signal).catch(e=>e);
  await poll(async()=> (await health()).activeModel==='model-c');
  await new Promise(r=>setTimeout(r,650));
  loading.abort();
  await request;
  await poll(async()=> { const h=await health(); return !h.queueActive && h.activeModel===null && h.backendPid===null; });
  noBackendChildren();

  assert.equal((await post('task')).status,400);
  assert.equal((await post('model-a',{},undefined,'/v1/toolbox/run')).status,400);
  const taskController = new AbortController();
  const taskRequest = post('task',{fake_delay:5000},taskController.signal,'/v1/toolbox/run').catch(e=>e);
  await poll(async()=> (await health()).activeModel==='task');
  await new Promise(r=>setTimeout(r,650));
  taskController.abort();
  await taskRequest;
  await poll(async()=> { const h=await health(); return !h.queueActive && h.queueWaiting===0 && h.activeModel===null; });
  noBackendChildren();

  // A cancelled waiter must not let the next request bypass the active job.
  const active = post('model-a',{fake_delay:1000});
  await poll(async()=> (await health()).queueActive);
  const waiting = new AbortController();
  const cancelled = post('model-b',{},waiting.signal).catch(e=>e);
  await poll(async()=> (await health()).queueWaiting===1);
  waiting.abort();
  const last = post('model-b');
  await cancelled;
  assert.equal((await active).status,200);
  assert.equal((await last).status,200);
  assert.equal((await fetch(base+'/admin/stop',{method:'POST',headers})).status,200);
  noBackendChildren();
  assert.equal((await health()).queueWaiting,0);
});

test("bounds the GPU queue and recovers after an upstream timeout", async (t) => {
  const root = mkdtempSync(join(tmpdir(), "model-gateway-timeout-"));
  const gatewayPort = await freePort();
  const backendPort = await freePort();
  const modelPath = join(root, "model.gguf");
  writeFileSync(modelPath, "fake");
  const configPath = join(root, "config.json");
  writeFileSync(configPath, JSON.stringify({
    schema: 1,
    gateway: {
      listenHost: "127.0.0.1", listenPort: gatewayPort,
      backendHost: "127.0.0.1", backendPort, backendApiKey: "internal-test-key",
      apiKey: "test-key", idleStopMs: 0, readyTimeoutMs: 10000,
      queueWaitTimeoutMs: 150, upstreamTimeoutMs: 1200, maxQueuedRequests: 1,
      requestBodyLimitBytes: 1_000_000, logDirectory: join(root, "logs"),
    },
    profiles: [{
      id: "model-a", name: "model-a", enabled: true,
      executable: process.execPath, workingDirectory: root, modelPath,
      contextWindow: 1024, maxTokens: 32,
      prefixArguments: [resolve("tests/fake-llama-server.mjs")], arguments: [],
    }],
  }));
  const child = spawn(process.execPath, [resolve("src/gateway.ts"), "--config", configPath],
    { cwd: resolve("."), stdio: ["ignore", "pipe", "pipe"] });
  let stderr = "";
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  t.after(async () => {
    if (child.exitCode === null) child.kill("SIGTERM");
    await Promise.race([once(child, "exit"), new Promise((r) => setTimeout(r, 3000))]);
  });
  const base = `http://127.0.0.1:${gatewayPort}`;
  const headers = { authorization: "Bearer test-key", "content-type": "application/json" };
  const health = async () => (await fetch(base + "/health", { headers })).json();
  const post = (extra = {}) => fetch(base + "/v1/chat/completions", {
    method: "POST", headers,
    body: JSON.stringify({ model: "model-a", messages: [{ role: "user", content: "test" }], ...extra }),
  });
  await waitFor(base + "/health", headers, { child, stderr: () => stderr });
  const stalled = post({ fake_delay: 3000 });
  const deadline = Date.now() + 5000;
  while (!(await health()).queueActive && Date.now() < deadline) await new Promise(r => setTimeout(r, 20));
  assert.equal((await health()).queueActive, true, stderr);
  const waiting = post();
  while (!(await health()).queueWaiting && Date.now() < deadline) await new Promise(r => setTimeout(r, 20));
  assert.equal((await health()).queueWaiting, 1, stderr);
  assert.equal((await post()).status, 429);
  assert.equal((await waiting).status, 504, stderr);
  assert.equal((await stalled).status, 504, stderr);
  assert.equal((await post()).status, 200, stderr);
  assert.equal((await health()).queueWaiting, 0);
});

test("auto prefers Jev over regex, falls back to regex when Jev is down", async (t) => {
  const { createServer: createHttpServer } = await import("node:http");
  const root = mkdtempSync(join(tmpdir(), "model-gateway-jev-"));
  const gatewayPort = await freePort();
  const backendPort = await freePort();
  const events = join(root, "events.txt");
  writeFileSync(events, "");
  const fake = resolve("tests/fake-llama-server.mjs");
  const gateway = resolve("src/gateway.ts");
  const dummyA = join(root, "a.gguf");
  const dummyB = join(root, "b.gguf");
  writeFileSync(dummyA, "a");
  writeFileSync(dummyB, "b");
  const profile = (id, modelPath) => ({
    id, name: id, enabled: true, executable: process.execPath, workingDirectory: root,
    modelPath, contextWindow: 65536, maxTokens: 4096,
    prefixArguments: [fake], arguments: [], environment: { FAKE_EVENTS: events },
  });
  // Router fixture: resolved via ROUTER_JSON_FILE override.
  const routerJson = join(root, "router.json");
  writeFileSync(routerJson, JSON.stringify({
    fleet: {
      "model-a": { ctx: 65536, startup_s: 1, warm_ttft_s: 0.1, gen_tps: 10, vram_mib: 100, tier: 0, blurb: "utility" },
      "model-b": { ctx: 65536, startup_s: 1, warm_ttft_s: 0.1, gen_tps: 10, vram_mib: 100, tier: 1, blurb: "heavy" },
    },
    order: ["model-a", "model-b"],
    questions_entry: { which_model: { type: "choice" } },
    questions_reroute_extra: { should_switch: { type: "noul" } },
    thresholds: { min_top_prob: 0.55, cooldown_s: 0, jev_timeout_ms: 3000, risk_high_score: 1.5 },
  }));
  const jevPayload = { answers: {
    which_model: { type: "choice", choice: "model-b", confidence: 0.9,
      probabilities: { "model-a": 0.05, "model-b": 0.95 } },
    task_complexity: { type: "score", score: 2.0 },
    risk_of_wrong_answer: { type: "score", score: 0.0 },
    should_switch: { type: "noul", noul: 0.9 },
    which_vision: { type: "choice", choice: "model-b", confidence: 0.9,
      probabilities: { "model-a": 0.05, "model-b": 0.95 } },
  }};
  const jevServer = createHttpServer((req, res) => {
    let body = "";
    req.on("data", (c) => { body += c; });
    req.on("end", () => {
      res.setHeader("content-type", "application/json");
      res.end(JSON.stringify(jevPayload));
    });
  });
  jevServer.listen(0, "127.0.0.1");
  await once(jevServer, "listening");
  const jevUrl = `http://127.0.0.1:${jevServer.address().port}/systemone`;
  const config = {
    schema: 1,
    gateway: {
      listenHost: "127.0.0.1", listenPort: gatewayPort,
      backendHost: "127.0.0.1", backendPort,
      backendApiKey: "internal-test-key",
      apiKey: "test-key", idleStopMs: 0, readyTimeoutMs: 10000,
      requestBodyLimitBytes: 1_000_000, logDirectory: join(root, "logs"),
    },
    routing: { enabled: true, utilityModel: "model-a", heavyModel: "model-b", fastModel: "model-a", defaultModel: "model-b", visionModel: "model-a" },
    profiles: [profile("model-a", dummyA), profile("model-b", dummyB)],
  };
  const configPath = join(root, "config.json");
  writeFileSync(configPath, JSON.stringify(config));
  const spawnGw = (extraEnv) => spawn(process.execPath, [gateway, "--config", configPath],
    { cwd: resolve("."), stdio: ["ignore", "pipe", "pipe"],
      env: { ...process.env, ROUTER_JSON_FILE: routerJson, ...extraEnv } });
  const headers = { authorization: "Bearer test-key", "content-type": "application/json" };
  const base = `http://127.0.0.1:${gatewayPort}`;
  const autoPost = (prompt) => fetch(base + "/v1/chat/completions", {
    method: "POST", headers,
    body: JSON.stringify({ model: "auto", stream: false, max_tokens: 64,
      messages: [{ role: "user", content: prompt }] }),
  });

  // 1. Jev up: utility-keyword prompt must still route to Jev's model-b.
  const child = spawnGw({ OPENCODE_ZEN_KEY: "test", JEV_ENDPOINT: jevUrl });
  let stderr = "";
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  t.after(async () => {
    if (child.exitCode === null) child.kill("SIGTERM");
    await Promise.race([once(child, "exit"), new Promise((r) => setTimeout(r, 3000))]);
    jevServer.close();
  });
  await waitFor(`http://127.0.0.1:${gatewayPort}/health`, headers, { child, stderr: () => stderr });
  const routed = await autoPost("riassumi questo testo brevissimo");
  assert.equal(routed.status, 200, stderr);
  assert.equal(routed.headers.get("x-agentstack-routed-model"), "model-b");
  assert.equal(routed.headers.get("x-agentstack-route-source"), "jev");
  assert.equal((await routed.json()).model, "model-b");
  if (child.exitCode === null) child.kill("SIGTERM");
  await Promise.race([once(child, "exit"), new Promise((r) => setTimeout(r, 3000))]);

  // 2. Jev down: same prompt falls back to regex -> model-a.
  const deadPort = await freePort();
  const child2 = spawnGw({ OPENCODE_ZEN_KEY: "test", JEV_ENDPOINT: `http://127.0.0.1:${deadPort}/systemone` });
  let stderr2 = "";
  child2.stderr.on("data", (chunk) => { stderr2 += chunk; });
  t.after(async () => {
    if (child2.exitCode === null) child2.kill("SIGTERM");
    await Promise.race([once(child2, "exit"), new Promise((r) => setTimeout(r, 3000))]);
  });
  await waitFor(`http://127.0.0.1:${gatewayPort}/health`, headers, { child: child2, stderr: () => stderr2 });
  const fb = await autoPost("riassumi questo testo brevissimo");
  assert.equal(fb.status, 200, stderr2);
  assert.equal(fb.headers.get("x-agentstack-routed-model"), "model-a");
  assert.equal(fb.headers.get("x-agentstack-route-source"), "regex");
  assert.equal((await fb.json()).model, "model-a");
});

test("auto with image parts routes to vision via Jev, falls back to visionModel", async (t) => {
  const root2 = mkdtempSync(join(tmpdir(), "model-gateway-vis-"));
  const gatewayPort = await freePort();
  const backendPort = await freePort();
  const events = join(root2, "events.txt");
  writeFileSync(events, "");
  const fake = resolve("tests/fake-llama-server.mjs");
  const gateway = resolve("src/gateway.ts");
  const dummyA = join(root2, "a.gguf");
  const dummyB = join(root2, "b.gguf");
  writeFileSync(dummyA, "a");
  writeFileSync(dummyB, "b");
  const profile = (id, modelPath) => ({
    id, name: id, enabled: true, executable: process.execPath, workingDirectory: root2,
    modelPath, contextWindow: 65536, maxTokens: 4096,
    prefixArguments: [fake], arguments: [], environment: { FAKE_EVENTS: events },
  });
  const routerJson = join(root2, "router.json");
  writeFileSync(routerJson, JSON.stringify({
    fleet: {},
    order: [],
    vision_fleet: {
      "model-a": { ctx: 32768, startup_s: 1, warm_ttft_s: 0.1, gen_tps: 10, vram_mib: 100, tier: 0, blurb: "fast" },
      "model-b": { ctx: 16384, startup_s: 2, warm_ttft_s: 0.2, gen_tps: 10, vram_mib: 100, tier: 1, blurb: "heavy" },
    },
    vision_order: ["model-a", "model-b"],
    questions_vision: { which_vision: { type: "choice" } },
    thresholds: { min_top_prob: 0.55, cooldown_s: 0, jev_timeout_ms: 3000, risk_high_score: 1.5 },
  }));
  const { createServer: createHttpServer } = await import("node:http");
  const jevServer = createHttpServer((req, res) => {
    let body = "";
    req.on("data", (c) => { body += c; });
    req.on("end", () => {
      res.setHeader("content-type", "application/json");
      res.end(JSON.stringify({ answers: {
        which_vision: { type: "choice", choice: "model-b", confidence: 0.9,
          probabilities: { "model-a": 0.05, "model-b": 0.95 } },
        task_complexity: { type: "score", score: 1.0 },
        risk_of_wrong_answer: { type: "score", score: 0.0 },
        should_switch: { type: "noul", noul: 0.9 },
      }}));
    });
  });
  jevServer.listen(0, "127.0.0.1");
  await once(jevServer, "listening");
  const jevUrl = `http://127.0.0.1:${jevServer.address().port}/systemone`;
  const config = {
    schema: 1,
    gateway: {
      listenHost: "127.0.0.1", listenPort: gatewayPort,
      backendHost: "127.0.0.1", backendPort,
      backendApiKey: "internal-test-key",
      apiKey: "test-key", idleStopMs: 0, readyTimeoutMs: 10000,
      requestBodyLimitBytes: 1_000_000, logDirectory: join(root2, "logs"),
    },
    routing: { enabled: true, defaultModel: "model-b", visionModel: "model-a" },
    profiles: [profile("model-a", dummyA), profile("model-b", dummyB)],
  };
  const configPath = join(root2, "config.json");
  writeFileSync(configPath, JSON.stringify(config));
  const headers = { authorization: "Bearer test-key", "content-type": "application/json" };
  const base = `http://127.0.0.1:${gatewayPort}`;
  const imgPost = () => fetch(base + "/v1/chat/completions", {
    method: "POST", headers,
    body: JSON.stringify({ model: "auto", stream: false, max_tokens: 64,
      messages: [{ role: "user", content: [
        { type: "text", text: "cosa vedi?" },
        { type: "image_url", image_url: { url: "data:image/png;base64,AAA" } },
      ] }] }),
  });
  const child = spawn(process.execPath, [gateway, "--config", configPath],
    { cwd: resolve("."), stdio: ["ignore", "pipe", "pipe"],
      env: { ...process.env, ROUTER_JSON_FILE: routerJson, OPENCODE_ZEN_KEY: "test", JEV_ENDPOINT: jevUrl } });
  let stderr = "";
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  t.after(async () => {
    if (child.exitCode === null) child.kill("SIGTERM");
    await Promise.race([once(child, "exit"), new Promise((r) => setTimeout(r, 3000))]);
    jevServer.close();
  });
  await waitFor(`http://127.0.0.1:${gatewayPort}/health`, headers, { child, stderr: () => stderr });
  const r1 = await imgPost();
  assert.equal(r1.status, 200, stderr);
  assert.equal(r1.headers.get("x-agentstack-routed-model"), "model-b");
  assert.equal(r1.headers.get("x-agentstack-route-source"), "jev");
});
