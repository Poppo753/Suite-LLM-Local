import test from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, mkdirSync, writeFileSync, symlinkSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { execFileSync } from "node:child_process";
import { createServer } from "node:http";
import { Command } from "@langchain/langgraph";
import { SqliteSaver } from "@langchain/langgraph-checkpoint-sqlite";
import { createProjectGraph, assertTasks } from "../src/workflow.mjs";
import { safeSave, safeRelative, createLiveServices } from "../src/runtime.mjs";

const tasks = [
  { id: "base", title: "Base", description: "Crea base", dependsOn: [], files: ["src/base.txt"], acceptance: "File esiste", tests: [] },
  { id: "feature", title: "Feature", description: "Usa base", dependsOn: ["base"], files: ["src/feature.txt"], acceptance: "File esiste", tests: [] },
];

test("eight-step graph pauses for approval, resumes, executes dependencies and documents", async () => {
  const root = mkdtempSync(join(tmpdir(), "project-graph-"));
  const events = [];
  const services = {
    save: safeSave,
    createIdea: async () => "# Idea\nRequisiti",
    expandSpec: async s => `# Spec\n${s.idea}`,
    reviewSpec: async () => [],
    createChecklist: async () => tasks,
    reviewChecklist: async () => [],
    executeTask: async (s, task) => {
      events.push(task.id);
      assert.equal(s.approval.root, root);
      await safeSave(root, task.files[0], task.id);
      return { files: task.files };
    },
    verify: async s => ({ passed: s.results.length === 2, issues: [], testsRun: 1 }),
    document: async () => "# Consegna\nVerificata",
  };
  const graph = createProjectGraph(services, SqliteSaver.fromConnString(":memory:"));
  const config = { configurable: { thread_id: "project-1" }, recursionLimit: 100 };
  await graph.invoke({ objective: "Progetto prova", kind: "project", root, results: [] }, config);
  let snapshot = await graph.getState(config);
  assert.equal(snapshot.tasks[0].interrupts[0].value.stage, "implementation-approval");
  assert.deepEqual(events, []);
  assert.match(readFileSync(join(root, "docs/agentstack/default/04-checklist.json"), "utf8"), /feature/);
  await graph.invoke(new Command({ resume: { approved: true, root } }), config);
  snapshot = await graph.getState(config);
  assert.equal(snapshot.values.phase, "complete");
  assert.deepEqual(events, ["base", "feature"]);
  assert.equal(readFileSync(join(root, "src/feature.txt"), "utf8"), "feature");
  assert.match(readFileSync(join(root, "docs/agentstack/default/08-handoff.md"), "utf8"), /Verificata/);
});

test("rejected approval leaves source untouched", async () => {
  const root = mkdtempSync(join(tmpdir(), "project-graph-reject-"));
  const services = {
    save: safeSave, createIdea: async () => "idea", expandSpec: async () => "spec",
    reviewSpec: async () => [], createChecklist: async () => tasks,
    reviewChecklist: async () => [], executeTask: async () => { throw new Error("Should not execute"); },
  };
  const graph = createProjectGraph(services, SqliteSaver.fromConnString(":memory:"));
  const config = { configurable: { thread_id: "project-2" } };
  await graph.invoke({ objective: "Test", root, results: [] }, config);
  await graph.invoke(new Command({ resume: { approved: false } }), config);
  assert.equal((await graph.getState(config)).values.phase, "rejected");
});

test("rejects cyclic task plans and unsafe paths", async () => {
  assert.throws(() => assertTasks([{ ...tasks[0], dependsOn: ["feature"] }, tasks[1]]), /Ciclo/);
  assert.throws(() => assertTasks([tasks[0], { ...tasks[1], dependsOn: [], files: tasks[0].files }]), /File condivisi/);
  assert.throws(() => safeRelative("../outside.txt"), /protetto/i);
  assert.throws(() => safeRelative(".git/config"), /protetto/i);
  const root = mkdtempSync(join(tmpdir(), "project-graph-path-"));
  await assert.rejects(safeSave(root, "../outside.txt", "bad"), /protetto/i);
});

test("review loops are bounded and SQLite resumes a paused project", async () => {
  const root = mkdtempSync(join(tmpdir(), "project-graph-durable-"));
  const db = join(root, "state.sqlite");
  let specReviews = 0, planReviews = 0;
  const services = {
    save: safeSave, createIdea: async () => "idea", expandSpec: async () => "spec",
    reviewSpec: async () => ++specReviews === 1 ? ["Manca un requisito"] : [],
    createChecklist: async () => tasks,
    reviewChecklist: async () => ++planReviews === 1 ? ["Manca un test"] : [],
    executeTask: async (s, task) => { await safeSave(root, task.files[0], task.id); return { files: task.files }; },
    verify: async () => ({ passed: true, issues: [], testsRun: 1 }), document: async () => "finale",
  };
  const config = { configurable: { thread_id: "durable" }, recursionLimit: 100 };
  const first = createProjectGraph(services, SqliteSaver.fromConnString(db));
  await first.invoke({ objective: "Test", root, results: [] }, config);
  assert.equal((await first.getState(config)).values.specAttempts, 2);
  assert.equal((await first.getState(config)).values.planAttempts, 2);
  const reopened = createProjectGraph(services, SqliteSaver.fromConnString(db));
  assert.equal((await reopened.getState(config)).tasks[0].interrupts[0].value.stage, "implementation-approval");
  await reopened.invoke(new Command({ resume: { approved: true, root } }), config);
  assert.equal((await reopened.getState(config)).values.phase, "complete");
});

test("independent tasks run concurrently, conflicting files wait for a later batch", async () => {
  const root = mkdtempSync(join(tmpdir(), "project-graph-parallel-"));
  const plan = [
    { ...tasks[0], id: "first", files: ["src/a.txt"] },
    { ...tasks[0], id: "second", files: ["src/b.txt"] },
    { ...tasks[0], id: "third", files: ["src/a.txt"], dependsOn: ["first"] },
  ];
  const batches = [];
  let active = 0, peak = 0;
  const services = {
    save: safeSave, createIdea: async () => "idea", expandSpec: async () => "spec",
    reviewSpec: async () => [], createChecklist: async () => plan, reviewChecklist: async () => [],
    executeTask: async (_s, task) => {
      active++; peak = Math.max(peak, active); batches.push(task.id);
      await new Promise(resolve => setTimeout(resolve, 20));
      active--;
      await safeSave(root, task.files[0], task.id);
      return { files: task.files };
    },
    verify: async () => ({ passed: true, issues: [], testsRun: 1 }), document: async () => "done",
  };
  const graph = createProjectGraph(services, SqliteSaver.fromConnString(":memory:"));
  const config = { configurable: { thread_id: "parallel" }, recursionLimit: 100 };
  await graph.invoke({ objective: "Test", root, results: [] }, config);
  await graph.invoke(new Command({ resume: { approved: true, root } }), config);
  assert.equal(peak, 2);
  assert.deepEqual(batches, ["first", "second", "third"]);
  assert.equal((await graph.getState(config)).values.phase, "complete");
});

test("scoped Git commit leaves unrelated staged files untouched", async () => {
  const root = mkdtempSync(join(tmpdir(), "project-graph-git-"));
  const git = (...args) => execFileSync("git.exe", args, { cwd: root, encoding: "utf8" }).trim();
  git("init", "-q");
  git("config", "user.name", "AgentStack Test");
  git("config", "user.email", "agentstack@example.invalid");
  writeFileSync(join(root, "unrelated.txt"), "not ours");
  writeFileSync(join(root, "ours.txt"), "ours");
  git("add", "unrelated.txt");
  await createLiveServices().commitBatch({ root, approval: { allowScopedGit: true } }, [{ id: "ours", files: ["ours.txt"] }]);
  assert.equal(git("show", "--pretty=format:", "--name-only", "HEAD"), "ours.txt");
  assert.equal(git("diff", "--cached", "--name-only"), "unrelated.txt");
});

test("protected names and symlink escape are rejected", async () => {
  const root = mkdtempSync(join(tmpdir(), "project-graph-safe-"));
  const outside = mkdtempSync(join(tmpdir(), "project-graph-outside-"));
  assert.throws(() => safeRelative("credentials.json"), /protetto/i);
  assert.throws(() => safeRelative("opencode.json"), /protetto/i);
  mkdirSync(join(root, "src"));
  symlinkSync(outside, join(root, "src", "linked"), "junction");
  await assert.rejects(safeSave(root, "src/linked/escape.txt", "bad"), /Collegamento/);
});

test("full graph uses gateway API, writes a project and runs an explicitly approved test suite", async () => {
  const root = mkdtempSync(join(tmpdir(), "project-graph-integration-"));
  const planned = [{ id: "create-sum", title: "Somma", description: "Implementa somma e test",
    phase: "implementation", dependsOn: [], files: ["demo/package.json", "demo/sum.js", "demo/sum.test.js"],
    acceptance: "sum(2,3) is 5", tests: ["node --test"] }];
  const generated = { files: [
    { path: "demo/package.json", content: JSON.stringify({ type: "module", scripts: { test: "node --test" } }) },
    { path: "demo/sum.js", content: "export const sum = (a, b) => a + b;\n" },
    { path: "demo/sum.test.js", content: "import { test } from 'node:test'; import { strict as assert } from 'node:assert'; import { sum } from './sum.js'; test('sum', () => assert.equal(sum(2, 3), 5));\n" },
  ], notes: "implemented" };
  const server = createServer(async (request, response) => {
    let body = "";
    for await (const part of request) body += part;
    const prompt = JSON.parse(body).messages[1].content;
    let content;
    if (prompt.startsWith("Crea un documento IDEA")) content = "# Idea\nA sum function";
    else if (prompt.startsWith("Espandi l'idea")) content = "# Spec\nsum(a,b) returns a+b";
    else if (prompt.startsWith("Verifica punto per punto")) content = "[]";
    else if (prompt.startsWith("Da questa specifica")) content = JSON.stringify(planned);
    else if (prompt.startsWith("Verifica questa checklist")) content = "[]";
    else if (prompt.startsWith("Implementa SOLO")) content = JSON.stringify(generated);
    else if (prompt.startsWith("Controlla i file")) content = JSON.stringify({ passed: true, issues: [] });
    else if (prompt.startsWith("Crea documentazione finale")) content = "# Handoff\nTests passed";
    else { response.writeHead(500).end("Unexpected prompt"); return; }
    response.writeHead(200, { "content-type": "application/json" });
    response.end(JSON.stringify({ choices: [{ message: { content } }] }));
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  try {
    const url = `http://127.0.0.1:${server.address().port}/v1`;
    const graph = createProjectGraph(createLiveServices({ gatewayUrl: url }), SqliteSaver.fromConnString(":memory:"));
    const config = { configurable: { thread_id: "integration" }, recursionLimit: 100 };
    await graph.invoke({ objective: "Create sum module", root, kind: "project", workflowId: "integration", results: [] }, config);
    assert.equal((await graph.getState(config)).tasks[0].interrupts[0].value.stage, "implementation-approval");
    await graph.invoke(new Command({ resume: { approved: true, root, allowTests: true, testDir: "demo" } }), config);
    const state = (await graph.getState(config)).values;
    assert.equal(state.phase, "complete");
    assert.equal(state.review.checks.length, 1);
    assert.equal(state.review.checks[0].exitCode, 0);
    assert.match(readFileSync(join(root, "docs/agentstack/integration/08-handoff.md"), "utf8"), /Tests passed/);
  } finally {
    await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
  }
});

test("checkpoint resumes a failed planning node without skipping the approval gate", async () => {
  const root = mkdtempSync(join(tmpdir(), "project-graph-crash-"));
  const db = join(root, "crash.sqlite");
  let attempts = 0;
  const services = {
    save: safeSave,
    createIdea: async () => "idea",
    expandSpec: async () => { if (++attempts === 1) throw new Error("temporary backend failure"); return "spec"; },
    reviewSpec: async () => [], createChecklist: async () => tasks, reviewChecklist: async () => [],
  };
  const config = { configurable: { thread_id: "crash" }, recursionLimit: 100 };
  const first = createProjectGraph(services, SqliteSaver.fromConnString(db));
  await assert.rejects(first.invoke({ objective: "Test", root, workflowId: "crash" }, config), /temporary backend failure/);
  const reopened = createProjectGraph(services, SqliteSaver.fromConnString(db));
  assert.deepEqual((await reopened.getState(config)).next, ["expandSpec"]);
  await reopened.invoke(null, config);
  assert.equal((await reopened.getState(config)).tasks[0].interrupts[0].value.stage, "implementation-approval");
  assert.equal(attempts, 2);
});
