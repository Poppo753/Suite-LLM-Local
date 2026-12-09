import { readFile, mkdir } from "node:fs/promises";
import { resolve, dirname } from "node:path";
import { Command } from "@langchain/langgraph";
import { SqliteSaver } from "@langchain/langgraph-checkpoint-sqlite";
import { createProjectGraph } from "./workflow.mjs";
import { assertApprovedRoot, createLiveServices } from "./runtime.mjs";

const args = process.argv.slice(2);
const option = name => { const i = args.indexOf(name); return i < 0 ? null : args[i + 1]; };
const flag = name => args.includes(name);
const command = args[0];
const project = resolve(import.meta.dirname, "../../..");
const policy = resolve(project, "security/workspace-policy.json");
const dbPath = process.env.PROJECT_GRAPH_DB ?? "F:/AI/AgentStack/state/project-workflows.sqlite";

if (!["start", "resume", "continue", "status"].includes(command)) {
  console.error("Uso: node src/cli.mjs start --root PATH --objective-file FILE --id ID [--kind project|implementation]");
  console.error("     node src/cli.mjs status --id ID");
  console.error("     node src/cli.mjs resume --id ID --approve|--reject [--root PATH] [--allow-tests] [--allow-scoped-git]");
  console.error("     node src/cli.mjs continue --id ID (riprende dopo crash, non supera un'approvazione)");
  process.exit(2);
}
const id = option("--id");
if (!id || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/.test(id)) throw new Error("ID workflow mancante o non valido.");
await mkdir(dirname(dbPath), { recursive: true });
const saver = SqliteSaver.fromConnString(dbPath);
const graph = createProjectGraph(createLiveServices({ model: process.env.PROJECT_GRAPH_MODEL ?? "qwen-27b-heavy" }), saver);
const config = { configurable: { thread_id: id }, recursionLimit: 100 };

if (command === "start") {
  const root = await assertApprovedRoot(option("--root") ?? "", policy);
  const objectiveFile = option("--objective-file");
  if (Boolean(objectiveFile) === flag("--objective-stdin")) throw new Error("Specificare esattamente uno tra --objective-file e --objective-stdin.");
  let objective;
  if (objectiveFile) objective = (await readFile(resolve(objectiveFile), "utf8")).trim();
  else {
    let input = "";
    for await (const chunk of process.stdin) {
      input += chunk.toString("utf8");
      if (input.length > 20_000) throw new Error("Obiettivo troppo lungo.");
    }
    objective = input.trim();
  }
  if (!objective || objective.length > 20_000) throw new Error("Obiettivo vuoto o troppo lungo.");
  const existing = await graph.getState(config);
  if (existing.values?.objective) throw new Error("ID gia usato; usare resume/status o un nuovo ID.");
  await graph.invoke({ objective, root, kind: option("--kind") ?? "project", workflowId: id, results: [],
    specAttempts: 0, planAttempts: 0, executionAttempts: 0 }, config);
} else if (command === "continue") {
  const before = await graph.getState(config);
  if (!before.values?.objective || !before.next?.length) throw new Error("Nessun workflow interrotto da riprendere.");
  if (before.tasks?.some(task => task.interrupts?.length)) throw new Error("Serve una decisione umana: usare resume, non continue.");
  await assertApprovedRoot(before.values.root, policy);
  await graph.invoke(null, config);
} else if (command === "resume") {
  const before = await graph.getState(config);
  if (!before.values?.objective || !before.tasks?.length) throw new Error("Nessun workflow sospeso per questo ID.");
  const stage = before.tasks[0]?.interrupts?.[0]?.value?.stage;
  let answer;
  if (stage === "implementation-approval") {
    const approved = flag("--approve");
    const root = approved ? await assertApprovedRoot(option("--root") ?? "", policy) : null;
    answer = { approved, root, allowTests: flag("--allow-tests"), allowScopedGit: flag("--allow-scoped-git"), testDir: option("--test-dir") ?? "." };
  } else if (stage === "spec-review" || stage === "plan-review") {
    answer = { approved: flag("--approve"), notes: option("--notes") ?? "" };
  } else if (stage === "execution-failed" || stage === "verification-failed") {
    answer = { retry: flag("--approve"), notes: option("--notes") ?? "" };
  } else throw new Error(`Interruzione inattesa: ${stage ?? "sconosciuta"}`);
  await graph.invoke(new Command({ resume: answer }), config);
}
const state = await graph.getState(config);
const interrupts = state.tasks?.flatMap(t => t.interrupts ?? []).map(i => i.value?.stage) ?? [];
console.log(JSON.stringify({ id, phase: state.values?.phase ?? null,
  root: state.values?.root ?? null, tasks: state.values?.tasks?.length ?? 0,
  completed: state.values?.results?.filter(r => r.ok).length ?? 0,
  pendingApproval: interrupts, next: state.next }, null, 2));
