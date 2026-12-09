import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { appendFileSync, createWriteStream, existsSync, mkdirSync, readFileSync, type WriteStream } from "node:fs";
import { dirname, isAbsolute, resolve } from "node:path";
import { once } from "node:events";
import { createConnection } from "node:net";

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };

type Profile = {
  kind?: "chat" | "task";
  id: string;
  name: string;
  enabled: boolean;
  executable?: string;
  workingDirectory?: string;
  modelPath?: string;
  contextWindow: number;
  maxTokens: number;
  prefixArguments?: string[];
  arguments?: string[];
  environment?: Record<string, string>;
  defaultSampling?: Record<string, Json>;
  reasonDisabled?: string;
};

type GatewayConfig = {
  schema: number;
  gateway: {
    listenHost: string;
    listenPort: number;
    backendHost: string;
    backendPort: number;
    backendApiKey: string;
    apiKey?: string;
    idleStopMs: number;
    readyTimeoutMs: number;
    queueWaitTimeoutMs?: number;
    upstreamTimeoutMs?: number;
    maxQueuedRequests?: number;
    requestBodyLimitBytes: number;
    logDirectory: string;
  };
  routing?: {
    enabled?: boolean;
    defaultModel?: string;
    fastModel?: string;
    utilityModel?: string;
    heavyModel?: string;
    visionModel?: string;
  };
  profiles: Profile[];
};

type TelemetryRecord = {
  schema: 1;
  timestamp: string;
  requestId: string;
  client: string;
  endpoint: "chat" | "toolbox";
  model: string;
  stream: boolean;
  requestBytes: number;
  queueWaitMs: number;
  modelReadyMs: number;
  firstResponseByteMs: number | null;
  e2eMs: number;
  status: number | null;
  responseBytes: number;
  outcome: "completed" | "aborted" | "failed";
  error?: string;
};

class Telemetry {
  private readonly directory: string;

  constructor(directory: string) {
    this.directory = directory;
    mkdirSync(directory, { recursive: true });
  }

  write(record: TelemetryRecord): void {
    const day = record.timestamp.slice(0, 10);
    appendFileSync(resolve(this.directory, `gateway-${day}.jsonl`), JSON.stringify(record) + "\n", "utf8");
  }
}

function safeClientTag(req: IncomingMessage): string {
  const explicit = req.headers["x-agentstack-client"];
  const candidate = typeof explicit === "string" ? explicit : req.headers["user-agent"];
  if (typeof candidate !== "string" || !candidate.trim()) return "unknown";
  // This is diagnostic metadata, never a prompt or a path. Keep it bounded.
  return candidate.replace(/[\r\n]/g, " ").slice(0, 120);
}

class SerialQueue {
  private tail: Promise<void> = Promise.resolve();
  waiting = 0;
  active = false;

  async run<T>(job: () => Promise<T>, signal?: AbortSignal): Promise<T> {
    this.waiting += 1;
    let release!: () => void;
    const previous = this.tail;
    this.tail = new Promise<void>((resolveTail) => { release = resolveTail; });
    let acquired = false;
    try {
      if (signal) {
        if (signal.aborted) throw signal.reason ?? new DOMException("Client disconnected", "AbortError");
        let abortWait!: () => void;
        const aborted = new Promise<never>((_resolve, reject) => {
          abortWait = () => reject(signal.reason ?? new DOMException("Client disconnected", "AbortError"));
          signal.addEventListener("abort", abortWait, { once: true });
        });
        try {
          await Promise.race([previous, aborted]);
        } finally {
          signal.removeEventListener("abort", abortWait);
        }
      } else {
        await previous;
      }
      if (signal?.aborted) throw signal.reason ?? new DOMException("Client disconnected", "AbortError");
      this.waiting -= 1;
      acquired = true;
      this.active = true;
      return await job();
    } finally {
      if (acquired) {
        this.active = false;
        release();
      } else {
        this.waiting -= 1;
        // Preserve strict serialization: a cancelled waiter releases the next
        // position only after the job ahead of it has actually completed.
        void previous.finally(release);
      }
    }
  }
}

class ModelManager {
  child: ChildProcessWithoutNullStreams | null = null;
  activeProfile: Profile | null = null;
  private logStream: WriteStream | null = null;
  private idleTimer: NodeJS.Timeout | null = null;
  private startupError: Error | null = null;
  private readonly config: GatewayConfig;
  private readonly configDir: string;

  constructor(config: GatewayConfig, configDir: string) {
    this.config = config;
    this.configDir = configDir;
  }

  private clearIdleTimer(): void {
    if (this.idleTimer) clearTimeout(this.idleTimer);
    this.idleTimer = null;
  }

  scheduleIdleStop(queue: SerialQueue): void {
    this.clearIdleTimer();
    const delay = this.config.gateway.idleStopMs;
    if (delay <= 0 || !this.child || queue.waiting > 0 || queue.active) return;
    this.idleTimer = setTimeout(() => {
      if (queue.waiting === 0 && !queue.active) {
        void queue.run(async () => {
          if (queue.waiting === 0) await this.stop("idle timeout");
        }).catch((error) => log("idle stop failed", error));
      }
    }, delay);
    this.idleTimer.unref();
  }

  private logDirectory(): string {
    const configured = this.config.gateway.logDirectory;
    return isAbsolute(configured) ? configured : resolve(this.configDir, configured);
  }

  async ensure(profile: Profile, signal?: AbortSignal): Promise<void> {
    this.clearIdleTimer();
    signal?.throwIfAborted();
    if (this.child && this.activeProfile?.id === profile.id && this.child.exitCode === null) return;
    await this.stop("model switch");
    try {
      await this.start(profile, signal);
    } catch (error) {
      await this.stop("startup failed or cancelled");
      throw error;
    }
  }

  private async start(profile: Profile, signal?: AbortSignal): Promise<void> {
    if (!profile.enabled) throw new Error(`Profilo disabilitato: ${profile.id}. ${profile.reasonDisabled ?? ""}`);
    if (!profile.executable || !profile.modelPath || !profile.workingDirectory) {
      throw new Error(`Profilo incompleto: ${profile.id}`);
    }
    const occupied = await this.backendPortBusy();
    if (occupied) {
      throw new Error(`La porta backend ${this.config.gateway.backendPort} risponde gia. Chiudi il llama-server esterno prima di continuare.`);
    }
    const args = [
      ...(profile.prefixArguments ?? []),
      "-m", profile.modelPath,
      "--alias", profile.id,
      "--host", this.config.gateway.backendHost,
      "--port", String(this.config.gateway.backendPort),
      "--api-key", this.config.gateway.backendApiKey,
      ...(profile.arguments ?? []),
    ];
    const logs = this.logDirectory();
    mkdirSync(logs, { recursive: true });
    const stamp = new Date().toISOString().replaceAll(":", "-");
    this.logStream = createWriteStream(resolve(logs, `${stamp}-${profile.id}.log`), { flags: "a" });
    this.startupError = null;
    log(`starting ${profile.id}`);
    const child = spawn(profile.executable, args, {
      cwd: profile.workingDirectory,
      env: { ...process.env, ...(profile.environment ?? {}) },
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
    });
    this.child = child;
    this.activeProfile = profile;
    child.stdout.pipe(this.logStream, { end: false });
    child.stderr.pipe(this.logStream, { end: false });
    child.once("error", (error) => {
      this.startupError = error;
      log(`process error for ${profile.id}`, error);
    });
    child.once("exit", (code, signal) => {
      this.logStream?.write(`\n[model-gateway] exit code=${code} signal=${signal}\n`);
      if (this.child === child) {
        this.child = null;
        this.activeProfile = null;
        this.logStream?.end();
        this.logStream = null;
      }
    });
    await this.waitReady(profile, child, signal);
    log(`ready ${profile.id} pid=${child.pid}`);
  }

  private async backendPortBusy(): Promise<boolean> {
    return new Promise((done) => {
      const socket = createConnection({ host: this.config.gateway.backendHost, port: this.config.gateway.backendPort });
      const finish = (busy: boolean) => { socket.destroy(); done(busy); };
      socket.once("connect", () => finish(true));
      socket.once("error", (error: NodeJS.ErrnoException) => finish(error.code !== "ECONNREFUSED"));
      socket.setTimeout(750, () => finish(true));
    });
  }

  private backendHeaders(): Record<string, string> {
    return { authorization: `Bearer ${this.config.gateway.backendApiKey}` };
  }

  private async waitReady(profile: Profile, child: ChildProcessWithoutNullStreams, signal?: AbortSignal): Promise<void> {
    const deadline = Date.now() + this.config.gateway.readyTimeoutMs;
    const base = `http://${this.config.gateway.backendHost}:${this.config.gateway.backendPort}`;
    let lastError: unknown = null;
    while (Date.now() < deadline) {
      signal?.throwIfAborted();
      if (this.startupError) throw this.startupError;
      if (child.exitCode !== null) throw new Error(`${profile.id} terminato durante l'avvio con codice ${child.exitCode}`);
      try {
        const health = await fetch(base + "/health", { headers: this.backendHeaders(), signal: AbortSignal.timeout(2000) });
        if (!health.ok) throw new Error(`/health: HTTP ${health.status}`);
        const models = await fetch(base + "/v1/models", { headers: this.backendHeaders(), signal: AbortSignal.timeout(2000) });
        if (!models.ok) throw new Error(`/v1/models: HTTP ${models.status}`);
        const catalog = await models.json() as { data?: Array<{ id?: unknown }> };
        if (!catalog.data?.some((item) => item.id === profile.id)) {
          throw new Error(`/v1/models non contiene l'alias ${profile.id}`);
        }
        return;
      } catch (error) {
        lastError = error;
      }
      await new Promise((resolveDelay) => setTimeout(resolveDelay, 500));
    }
    throw new Error(`Timeout avvio ${profile.id}: ${String(lastError)}`);
  }

  async stop(reason: string): Promise<void> {
    this.clearIdleTimer();
    const child = this.child;
    if (!child) return;
    log(`stopping ${this.activeProfile?.id ?? "unknown"}: ${reason}`);
    if (child.exitCode !== null) {
      if (this.child === child) {
        this.child = null;
        this.activeProfile = null;
        this.logStream?.end();
        this.logStream = null;
      }
      return;
    }
    // Kill the owned tree before the launcher exits (venv Python owns a child).
    const closed = once(child, "close");
    let timer: NodeJS.Timeout | undefined;
    try {
      if (process.platform === "win32" && child.pid) {
        const killer = spawn(resolve(process.env.SystemRoot ?? "C:/Windows", "System32/taskkill.exe"),
          ["/PID", String(child.pid), "/T", "/F"], { windowsHide: true, stdio: "ignore" });
        const [code] = await once(killer, "exit");
        if (code !== 0 && child.exitCode === null) throw new Error(`Tree stop failed: ${code}`);
      } else {
        child.kill("SIGTERM");
      }
      await Promise.race([closed, new Promise<never>((_ok, reject) => {
        timer = setTimeout(() => reject(new Error("Backend tree did not close")), 10000);
      })]);
    } finally {
      if (timer) clearTimeout(timer);
    }
    if (await this.backendPortBusy()) throw new Error("Backend port still occupied after tree stop; refusing model switch");
    if (this.child === child) {
      this.child = null;
      this.activeProfile = null;
      this.logStream?.end();
      this.logStream = null;
    }
  }
}

function log(message: string, error?: unknown): void {
  const suffix = error ? `: ${error instanceof Error ? error.message : String(error)}` : "";
  process.stderr.write(`[${new Date().toISOString()}] ${message}${suffix}\n`);
}

function loadConfig(path: string): GatewayConfig {
  const config = JSON.parse(readFileSync(path, "utf8")) as GatewayConfig;
  if (config.schema !== 1) throw new Error("Schema configurazione non supportato.");
  if (!["127.0.0.1", "::1"].includes(config.gateway.listenHost)) throw new Error("Il gateway deve ascoltare soltanto su loopback.");
  if (!["127.0.0.1", "::1"].includes(config.gateway.backendHost)) throw new Error("Il backend deve ascoltare soltanto su loopback.");
  if (config.gateway.listenPort === config.gateway.backendPort) throw new Error("Le porte gateway e backend devono essere differenti.");
  if (!config.gateway.backendApiKey) throw new Error("backendApiKey e obbligatoria per proteggere llama-server da richieste browser locali.");
  for (const key of ["queueWaitTimeoutMs", "upstreamTimeoutMs", "maxQueuedRequests"] as const) {
    const value = config.gateway[key];
    if (value !== undefined && (!Number.isInteger(value) || value <= 0)) throw new Error(`${key} deve essere un intero positivo.`);
  }
  const ids = new Set<string>();
  for (const profile of config.profiles) {
    if (!profile.id || ids.has(profile.id)) throw new Error(`ID profilo vuoto o duplicato: ${profile.id}`);
    ids.add(profile.id);
    if (!Number.isInteger(profile.contextWindow) || profile.contextWindow <= 0) throw new Error(`Context non valido: ${profile.id}`);
    if (profile.enabled) {
      for (const [label, value] of [["executable", profile.executable], ["workingDirectory", profile.workingDirectory], ["modelPath", profile.modelPath]] as const) {
        if (!value || !isAbsolute(value)) throw new Error(`${label} deve essere assoluto: ${profile.id}`);
        if (!existsSync(value)) throw new Error(`${label} non trovato per ${profile.id}: ${value}`);
      }
    }
  }
  return config;
}

async function readJson(req: IncomingMessage, limit: number): Promise<Record<string, Json>> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of req) {
    const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    size += buffer.length;
    if (size > limit) throw Object.assign(new Error("Corpo richiesta troppo grande."), { statusCode: 413 });
    chunks.push(buffer);
  }
  const parsed = JSON.parse(Buffer.concat(chunks).toString("utf8")) as unknown;
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("JSON deve essere un oggetto.");
  return parsed as Record<string, Json>;
}

function sendJson(res: ServerResponse, status: number, payload: Json): void {
  if (res.headersSent) return;
  const data = Buffer.from(JSON.stringify(payload));
  res.writeHead(status, { "content-type": "application/json; charset=utf-8", "content-length": data.length });
  res.end(data);
}

function textFromMessages(value: Json | undefined): string {
  if (!Array.isArray(value)) return "";
  return value.map((message) => {
    if (!message || typeof message !== "object" || Array.isArray(message)) return "";
    const content = (message as Record<string, Json>).content;
    if (typeof content === "string") return content;
    if (!Array.isArray(content)) return "";
    return content.map((part) => part && typeof part === "object" && !Array.isArray(part) && typeof (part as Record<string, Json>).text === "string" ? (part as Record<string, Json>).text as string : "").join(" ");
  }).join(" ").toLowerCase();
}

type RouteSource = "jev" | "regex";

let routerCfgCache: { dir: string; cfg: Record<string, any> } | null = null;
let jevLastSwitchAt = 0;

function routerFile(configDir: string, name: string): string | null {
  const candidates = [
    process.env[name === "router.json" ? "ROUTER_JSON_FILE" : "ZEN_KEY_FILE"] ?? "",
    resolve(configDir, "../../router", name),
    resolve(configDir, "../router", name),
  ];
  for (const c of candidates) {
    if (!c) continue;
    try {
      readFileSync(c, "utf8");
      return c;
    } catch { /* try next */ }
  }
  return null;
}

function loadRouterCfg(configDir: string): Record<string, any> | null {
  try {
    if (routerCfgCache && routerCfgCache.dir === configDir) return routerCfgCache.cfg;
    const file = routerFile(configDir, "router.json");
    if (!file) return null;
    const cfg = JSON.parse(readFileSync(file, "utf8")) as Record<string, any>;
    routerCfgCache = { dir: configDir, cfg };
    return cfg;
  } catch {
    return null;
  }
}

function zenKey(configDir: string): string | null {
  const env = (process.env.OPENCODE_ZEN_KEY ?? "").trim();
  if (env) return env;
  try {
    const file = routerFile(configDir, "zen_key.txt");
    if (!file) return null;
    const fileKey = readFileSync(file, "utf8").trim();
    return fileKey || null;
  } catch {
    return null;
  }
}

function mustProfile(id: string, profiles: Map<string, Profile>): Profile {
  const profile = profiles.get(id);
  if (!profile || !profile.enabled || profile.kind === "task") throw new Error(`Profilo router non disponibile: ${id}`);
  return profile;
}

function argmaxProbs(answer: any): [string | null, number] {
  const probs = answer?.probabilities;
  if (!probs || typeof probs !== "object") {
    return typeof answer?.choice === "string"
      ? [answer.choice as string, Number(answer?.confidence ?? 0) || 0]
      : [null, 0];
  }
  let best: string | null = null;
  let bestP = 0;
  for (const [k, v] of Object.entries(probs)) {
    const f = Number(v);
    if (Number.isFinite(f) && f > bestP) { best = k; bestP = f; }
  }
  return [best, bestP];
}

function complexityDefault(score: number, order: string[], usable: string[]): string {
  const wantIdx = Math.min(score < 0.5 ? 0 : score < 1.5 ? 1 : score < 2.5 ? 2 : 3, order.length - 1);
  const wantId = order[wantIdx];
  const below = usable.filter((m) => order.indexOf(m) <= order.indexOf(wantId));
  if (below.length > 0) return below.reduce((a, b) => (order.indexOf(a) >= order.indexOf(b) ? a : b));
  return usable.reduce((a, b) => (order.indexOf(a) <= order.indexOf(b) ? a : b));
}

async function jevRouteProfile(
  wanted: string, maxTokens: number, activeId: string | null,
  configDir: string, profiles: Map<string, Profile>,
): Promise<Profile> {
  const cfg = loadRouterCfg(configDir);
  const key = zenKey(configDir);
  if (!cfg || !key) throw new Error("router unavailable");
  const fleet = cfg.fleet as Record<string, any>;
  const order = cfg.order as string[];
  const th = cfg.thresholds as Record<string, number>;
  const est = Math.max(1, Math.floor(wanted.length / 4));
  const need = Math.ceil(est * 1.2);
  const fitting = order.filter((id) => (fleet[id]?.ctx ?? 0) >= need);
  const usable = fitting.length > 0
    ? fitting
    : [order.reduce((a, b) => ((fleet[a]?.ctx ?? 0) >= (fleet[b]?.ctx ?? 0) ? a : b))];
  const fleetLines = order.map((id) =>
    `  ${id}(ctx=${fleet[id]?.ctx},startup=${fleet[id]?.startup_s}s,warm=${fleet[id]?.warm_ttft_s}s,tier=${fleet[id]?.tier}): ${fleet[id]?.blurb}`).join("\n");
  const stateText = `TASK: ${wanted.slice(0, 1500)}\nFLEET:\n${fleetLines}\nRUNTIME: active=${activeId ?? "none"} queue=0 est_tokens=${est} max_tokens=${maxTokens}`;
  const questions = { ...(cfg.questions_entry as object), ...(cfg.questions_reroute_extra as object) };
  const endpoint = process.env.JEV_ENDPOINT ?? "https://opencode.ai/zen/v1/systemone";
  const res = await fetch(endpoint, {
    method: "POST",
    headers: { "content-type": "application/json", authorization: `Bearer ${key}`, "user-agent": "local-router" },
    body: JSON.stringify({ model: "jev-1.13-free", state: stateText, questions }),
    signal: AbortSignal.timeout(Number(th?.jev_timeout_ms ?? 800)),
  });
  if (!res.ok) throw new Error(`systemone HTTP ${res.status}`);
  const data = await res.json() as any;
  const answers = data?.answers;
  if (!answers || typeof answers !== "object") throw new Error("bad systemone shape");
  let [pick, prob] = argmaxProbs(answers.which_model);
  if (!pick || !usable.includes(pick)) {
    let b: string | null = null;
    let bp = -1;
    const probs = answers.which_model?.probabilities ?? {};
    for (const [k, v] of Object.entries(probs)) {
      const f = Number(v);
      if (usable.includes(k) && Number.isFinite(f) && f > bp) { b = k; bp = f; }
    }
    pick = b;
    prob = bp;
  }
  const minProb = Number(th?.min_top_prob ?? 0.55);
  const complexity = Number(answers.task_complexity?.score ?? 1);
  const risk = Number(answers.risk_of_wrong_answer?.score ?? 0);
  const wantSwitch = Number(answers.should_switch?.noul ?? 0) >= 0.5;
  const active = activeId && usable.includes(activeId) ? activeId : null;
  let finalId: string;
  if (!pick || prob < minProb) {
    finalId = active ?? complexityDefault(complexity, order, usable);
  } else if (!active || pick === active) {
    finalId = pick;
  } else if (!wantSwitch) {
    finalId = active;
  } else if (Date.now() - jevLastSwitchAt < Number(th?.cooldown_s ?? 30) * 1000
    && risk < Number(th?.risk_high_score ?? 1.5)) {
    finalId = active;
  } else {
    finalId = pick;
    jevLastSwitchAt = Date.now();
  }
  return mustProfile(finalId, profiles);
}

function regexAutoProfile(wanted: string, maxTokens: number, routing: NonNullable<GatewayConfig["routing"]>, profiles: Map<string, Profile>): Profile {
  const pick = (id: string | undefined, fallback: string): Profile => {
    const profile = profiles.get(id ?? fallback);
    if (!profile || !profile.enabled || profile.kind === "task") throw new Error(`Profilo router non disponibile: ${id ?? fallback}`);
    return profile;
  };
  // The router is intentionally deterministic: it never sends the prompt to a
  // second classifier model, so it preserves the single-model GPU invariant.
  if (/\b(riassumi|traduci|riformatta|elenca|estrai|brevissim|salut)/.test(wanted) && maxTokens <= 1024)
    return pick(routing.utilityModel, "qwen-4b-utility");
  if (/\b(analisi approfondita|ragionamento complesso|architettura|debug complesso|confronta.*trade|piano dettagliato|verifica rigorosa)\b/.test(wanted) || maxTokens > 4096)
    return pick(routing.heavyModel, "qwen-27b-heavy");
  if (/\b(rapido|semplice|bozza|classifica|titolo|email breve)\b/.test(wanted))
    return pick(routing.fastModel, "qwen-9b-fast");
  return pick(routing.defaultModel, "qwen-35b-agent");
}

function messageMedia(messages: unknown): { hasImage: boolean; hasVideo: boolean; hasAudio: boolean } {
  const found = { hasImage: false, hasVideo: false, hasAudio: false };
  const parts: unknown[] = [];
  if (Array.isArray(messages)) {
    for (const m of messages) {
      const c = (m as Record<string, unknown>)?.content;
      if (typeof c === "string") continue;
      if (Array.isArray(c)) parts.push(...c);
    }
  }
  for (const p of parts) {
    if (!p || typeof p !== "object") continue;
    const t = String((p as Record<string, unknown>).type ?? "");
    const o = p as Record<string, unknown>;
    if (t === "image_url" || t === "image" || "image_url" in o) found.hasImage = true;
    else if (t === "video_url" || t === "video" || "video_url" in o) found.hasVideo = true;
    else if (t === "input_audio" || t === "audio" || "input_audio" in o) found.hasAudio = true;
  }
  return found;
}

async function jevVisionRoute(
  wanted: string, activeId: string | null,
  configDir: string, profiles: Map<string, Profile>,
): Promise<Profile> {
  const cfg = loadRouterCfg(configDir);
  const key = zenKey(configDir);
  if (!cfg || !key) throw new Error("router unavailable");
  const vfleet = cfg.vision_fleet as Record<string, any>;
  const vorder = cfg.vision_order as string[];
  const th = cfg.thresholds as Record<string, number>;
  const fleetLines = vorder.map((id) =>
    `  ${id}(ctx=${vfleet[id]?.ctx},startup=${vfleet[id]?.startup_s}s,tier=${vfleet[id]?.tier}): ${vfleet[id]?.blurb}`).join("\n");
  const taskText = wanted.trim() || "(no text, image only)";
  const stateText = `TASK: ${taskText.slice(0, 1500)}\nVISION_FLEET:\n${fleetLines}\nRUNTIME: active=${activeId ?? "none"} media=image`;
  const questions = cfg.questions_vision as object;
  const endpoint = process.env.JEV_ENDPOINT ?? "https://opencode.ai/zen/v1/systemone";
  const res = await fetch(endpoint, {
    method: "POST",
    headers: { "content-type": "application/json", authorization: `Bearer ${key}`, "user-agent": "local-router" },
    body: JSON.stringify({ model: "jev-1.13-free", state: stateText, questions }),
    signal: AbortSignal.timeout(Number(th?.jev_timeout_ms ?? 800)),
  });
  if (!res.ok) throw new Error(`systemone HTTP ${res.status}`);
  const data = await res.json() as any;
  const answers = data?.answers;
  if (!answers || typeof answers !== "object") throw new Error("bad systemone shape");
  const minProb = Number(th?.min_top_prob ?? 0.55);
  const risk = Number(answers.risk_of_wrong_answer?.score ?? 0);
  const complexity = Number(answers.task_complexity?.score ?? 1);
  const wantSwitch = Number(answers.should_switch?.noul ?? 0) >= 0.5;
  const cooling = Date.now() - jevLastSwitchAt < Number(th?.cooldown_s ?? 30) * 1000;
  const blind = !activeId || !vorder.includes(activeId);
  let [pick, prob] = argmaxProbs(answers.which_vision);
  if (!pick || !vorder.includes(pick)) { pick = null; prob = 0; }
  const fastDefault = vorder[0];
  const heavyDefault = vorder[vorder.length - 1];
  let finalId: string;
  if (pick === null || prob < minProb) {
    finalId = (complexity >= 2.5 || risk >= Number(th?.risk_high_score ?? 1.5)) ? heavyDefault : fastDefault;
    if (!blind && finalId === activeId) return mustProfile(finalId, profiles);
    if (blind && finalId === heavyDefault && cooling) finalId = fastDefault;
  } else if (pick === activeId) {
    return mustProfile(pick, profiles);
  } else if (!wantSwitch && !blind) {
    return mustProfile(activeId as string, profiles);
  } else if (pick === heavyDefault && cooling && risk < Number(th?.risk_high_score ?? 1.5)) {
    // Cooldown gates heavy omni, never light minicpm-v. A blind model can never hold.
    finalId = blind ? fastDefault : (activeId as string);
  } else if (blind && !wantSwitch) {
    finalId = fastDefault;
  } else {
    finalId = pick;
  }
  if (finalId !== activeId) jevLastSwitchAt = Date.now();
  return mustProfile(finalId, profiles);
}

async function chooseAutoProfile(
  body: Record<string, Json>, config: GatewayConfig, profiles: Map<string, Profile>,
  activeId: string | null, configDir: string,
): Promise<{ profile: Profile; source: RouteSource }> {
  const routing = config.routing ?? {};
  const wanted = textFromMessages(body.messages);
  const maxTokens = typeof body.max_tokens === "number" ? body.max_tokens : 0;
  const media = messageMedia(body.messages);
  if (media.hasImage) {
    // Images are fatal to text-only backends (HTTP 500 without mmproj):
    // a blind model can never hold the turn. Jev picks fast vs heavy
    // vision; any failure falls back to the configured vision model.
    try {
      return { profile: await jevVisionRoute(wanted, activeId, configDir, profiles), source: "jev" };
    } catch (error) {
      log("jev vision failed, vision fallback", error);
      return { profile: mustProfile(routing.visionModel ?? "minicpm-v", profiles), source: "regex" };
    }
  }
  try {
    return { profile: await jevRouteProfile(wanted, maxTokens, activeId, configDir, profiles), source: "jev" };
  } catch (error) {
    log("jev route failed, regex fallback", error);
    return { profile: regexAutoProfile(wanted, maxTokens, routing, profiles), source: "regex" };
  }
}

async function main(): Promise<void> {
  const configFlag = process.argv.indexOf("--config");
  if (configFlag < 0 || !process.argv[configFlag + 1]) throw new Error("Uso: node gateway.ts --config PERCORSO [--check-config]");
  const configPath = resolve(process.argv[configFlag + 1]);
  const config = loadConfig(configPath);
  if (process.argv.includes("--check-config")) {
    process.stdout.write(`Configurazione valida: ${config.profiles.filter((p) => p.enabled).length} profili abilitati.\n`);
    return;
  }
  const profiles = new Map(config.profiles.map((profile) => [profile.id, profile]));
  const queue = new SerialQueue();
  const manager = new ModelManager(config, dirname(configPath));
  const configuredLogs = config.gateway.logDirectory;
  const telemetryDirectory = resolve(isAbsolute(configuredLogs) ? configuredLogs : resolve(dirname(configPath), configuredLogs), "telemetry");
  const telemetry = new Telemetry(telemetryDirectory);

  const server = createServer(async (req, res) => {
    try {
      const url = new URL(req.url ?? "/", `http://${config.gateway.listenHost}:${config.gateway.listenPort}`);
      if (config.gateway.apiKey) {
        const expected = `Bearer ${config.gateway.apiKey}`;
        if (req.headers.authorization !== expected) return sendJson(res, 401, { error: { message: "API key locale non valida." } });
      }
      if (req.method === "GET" && url.pathname === "/health") {
        return sendJson(res, 200, {
          status: "ok",
          activeModel: manager.activeProfile?.id ?? null,
          backendPid: manager.child?.pid ?? null,
          queueActive: queue.active,
          queueWaiting: queue.waiting,
        });
      }
      if (req.method === "GET" && url.pathname === "/v1/models") {
        return sendJson(res, 200, {
          object: "list",
          data: [...(config.routing?.enabled ? [{ id: "auto", kind: "chat", object: "model", owned_by: "local-router", context_window: 0 }] : []), ...config.profiles.filter((p) => p.enabled).map((p) => ({
            id: p.id, kind: p.kind ?? "chat", object: "model", owned_by: "local", context_window: p.contextWindow,
          }))],
        });
      }
      if (req.method === "POST" && url.pathname === "/admin/stop") {
        await queue.run(() => manager.stop("admin request"));
        return sendJson(res, 200, { stopped: true });
      }
      if (req.method === "POST" && ["/v1/chat/completions", "/v1/toolbox/run"].includes(url.pathname)) {
        if (queue.waiting >= (config.gateway.maxQueuedRequests ?? 8)) {
          res.setHeader("retry-after", "5");
          return sendJson(res, 429, { error: { message: "Coda GPU piena; riprovare piu tardi." } });
        }
        const taskRequest = url.pathname === "/v1/toolbox/run";
        const body = await readJson(req, config.gateway.requestBodyLimitBytes);
        const modelId = typeof body.model === "string" ? body.model : "";
        const auto = modelId === "auto" && config.routing?.enabled === true;
        const routed = auto
          ? await chooseAutoProfile(body, config, profiles, manager.activeProfile?.id ?? null, dirname(configPath))
          : { profile: profiles.get(modelId), source: "explicit" as const };
        const profile = routed.profile;
        if (!profile) return sendJson(res, 404, { error: { message: `Modello sconosciuto: ${modelId}` } });
        if (!profile.enabled) return sendJson(res, 409, { error: { message: `Modello disabilitato: ${modelId}. ${profile.reasonDisabled ?? ""}` } });
        if ((profile.kind === "task") !== taskRequest) return sendJson(res, 400, { error: { message: "Endpoint incompatibile con il profilo." } });
        const controller = new AbortController();
        let queueTimedOut = false;
        let upstreamTimedOut = false;
        let upstreamTimer: NodeJS.Timeout | undefined;
        const queueTimer = setTimeout(() => {
          queueTimedOut = true;
          controller.abort(Object.assign(new Error("Timeout attesa coda GPU."), { name: "TimeoutError", statusCode: 504 }));
        }, config.gateway.queueWaitTimeoutMs ?? 1_200_000);
        queueTimer.unref();
        const startedAt = Date.now();
        const requestId = crypto.randomUUID();
        let queueWaitMs = 0;
        let modelReadyMs = 0;
        let firstResponseByteMs: number | null = null;
        let upstreamStatus: number | null = null;
        let responseBytes = 0;
        let outcome: TelemetryRecord["outcome"] = "completed";
        let telemetryError: string | undefined;
        const requestBytes = Buffer.byteLength(JSON.stringify(body));
        res.once("close", () => {
          if (!res.writableEnded) controller.abort(new DOMException("Client disconnected", "AbortError"));
        });
        try {
          await queue.run(async () => {
            try {
            clearTimeout(queueTimer);
            queueWaitMs = Date.now() - startedAt;
            if (controller.signal.aborted || res.destroyed) return;
            if (auto) {
              res.setHeader("x-agentstack-routed-model", profile.id);
              res.setHeader("x-agentstack-route-source", routed.source);
            }
            await manager.ensure(profile, controller.signal);
            modelReadyMs = Date.now() - startedAt - queueWaitMs;
            if (controller.signal.aborted || res.destroyed) return;
            upstreamTimer = setTimeout(() => {
              upstreamTimedOut = true;
              controller.abort(Object.assign(new Error("Timeout inferenza upstream."), { name: "TimeoutError", statusCode: 504 }));
            }, config.gateway.upstreamTimeoutMs ?? 1_200_000);
            upstreamTimer.unref();
            const upstreamBody = { ...(profile.defaultSampling ?? {}), ...body, model: profile.id };
            const fetchUpstream = (requestBody: Record<string, Json>) => fetch(
              `http://${config.gateway.backendHost}:${config.gateway.backendPort}${url.pathname}`,
              {
                method: "POST",
                headers: {
                  "content-type": "application/json",
                  authorization: `Bearer ${config.gateway.backendApiKey}`,
                },
                body: JSON.stringify(requestBody),
                signal: controller.signal,
              },
            );
            let upstream = await fetchUpstream(upstreamBody);
            if (upstream.status === 400 && "response_format" in upstreamBody) {
              const errorText = await upstream.text();
              if (/failed to (?:initialize samplers|parse grammar)/i.test(errorText)) {
                const retryBody = { ...upstreamBody };
                delete retryBody.response_format;
                log(`retrying ${profile.id} without incompatible response_format grammar`);
                upstream = await fetchUpstream(retryBody);
              } else {
                res.statusCode = upstream.status;
                res.setHeader("content-type", upstream.headers.get("content-type") ?? "text/plain; charset=utf-8");
                return res.end(errorText);
              }
            }
            upstreamStatus = upstream.status;
            firstResponseByteMs = Date.now() - startedAt;
            res.statusCode = upstream.status;
            for (const header of ["content-type", "cache-control"]) {
              const value = upstream.headers.get(header);
              if (value) res.setHeader(header, value);
            }
            if (!upstream.body) return res.end();
            const reader = upstream.body.getReader();
            while (true) {
              const { done, value } = await reader.read();
              if (done) break;
              responseBytes += value.byteLength;
              if (res.destroyed) {
                controller.abort();
                break;
              }
              if (!res.write(value)) {
                await Promise.race([once(res, "drain"), once(res, "close")]);
                if (res.destroyed) {
                  controller.abort();
                  break;
                }
              }
            }
            if (!res.destroyed) res.end();
            } finally {
              if (upstreamTimer) clearTimeout(upstreamTimer);
              // A timed-out backend may still occupy the GPU; teardown before releasing the queue.
              if (upstreamTimedOut || (taskRequest && controller.signal.aborted)) {
                await manager.stop(upstreamTimedOut ? "upstream timeout" : "task client cancelled");
              }
            }
          }, controller.signal);
        } catch (error) {
          outcome = queueTimedOut || upstreamTimedOut ? "failed" : controller.signal.aborted ? "aborted" : "failed";
          telemetryError = error instanceof Error ? error.name : "unknown";
          if (queueTimedOut || upstreamTimedOut) {
            upstreamStatus = 504;
            throw Object.assign(new Error(queueTimedOut ? "Timeout attesa coda GPU." : "Timeout inferenza upstream."), { statusCode: 504 });
          }
          throw error;
        } finally {
          clearTimeout(queueTimer);
          manager.scheduleIdleStop(queue);
          if (res.destroyed || (controller.signal.aborted && !queueTimedOut && !upstreamTimedOut)) outcome = "aborted";
          telemetry.write({
            schema: 1,
            timestamp: new Date().toISOString(),
            requestId,
            client: safeClientTag(req),
            endpoint: taskRequest ? "toolbox" : "chat",
            model: profile.id,
            stream: body.stream === true,
            requestBytes,
            queueWaitMs,
            modelReadyMs,
            firstResponseByteMs,
            e2eMs: Date.now() - startedAt,
            status: upstreamStatus,
            responseBytes,
            outcome,
            ...(telemetryError ? { error: telemetryError } : {}),
          });
        }
        return;
      }
      sendJson(res, 404, { error: { message: "Endpoint non trovato." } });
    } catch (error) {
      if (res.destroyed || (error instanceof Error && error.name === "AbortError")) return;
      log("request failed", error);
      const status = typeof error === "object" && error && "statusCode" in error ? Number((error as { statusCode: unknown }).statusCode) : 500;
      if (res.headersSent) { res.destroy(); return; }
      sendJson(res, status, { error: { message: error instanceof Error ? error.message : String(error) } });
    }
  });

  const shutdown = async (signal: string): Promise<void> => {
    log(`shutdown ${signal}`);
    server.close();
    await manager.stop(`gateway ${signal}`);
    process.exit(0);
  };
  process.once("SIGINT", () => { void shutdown("SIGINT"); });
  process.once("SIGTERM", () => { void shutdown("SIGTERM"); });
  server.listen(config.gateway.listenPort, config.gateway.listenHost, () => {
    log(`gateway listening on http://${config.gateway.listenHost}:${config.gateway.listenPort}`);
  });
}

main().catch((error) => {
  log("fatal", error);
  process.exitCode = 1;
});
