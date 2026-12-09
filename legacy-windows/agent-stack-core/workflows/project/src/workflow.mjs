import { Annotation, END, START, StateGraph, interrupt } from "@langchain/langgraph";
import { safeRelative } from "./runtime.mjs";

const State = Annotation.Root({
  objective: Annotation(), root: Annotation(), kind: Annotation(), workflowId: Annotation(),
  inventory: Annotation(),
  idea: Annotation(), spec: Annotation(), specIssues: Annotation(), specAttempts: Annotation(),
  tasks: Annotation(), planIssues: Annotation(), planAttempts: Annotation(),
  approval: Annotation(), results: Annotation(), review: Annotation(),
  executionAttempts: Annotation(), repairNotes: Annotation(), finalDocs: Annotation(), phase: Annotation(),
});

function assertTasks(tasks) {
  if (!Array.isArray(tasks) || !tasks.length) throw new Error("La checklist non contiene task.");
  const ids = new Set();
  for (const task of tasks) {
    if (!task || !/^[a-z][a-z0-9-]{0,39}$/.test(task.id ?? "")) throw new Error("ID task non valido.");
    if (ids.has(task.id)) throw new Error(`ID task duplicato: ${task.id}`);
    ids.add(task.id);
    if (!task.title || !task.description || !task.acceptance || !Array.isArray(task.dependsOn) || !Array.isArray(task.files) || !task.files.length || !Array.isArray(task.tests)) {
      throw new Error(`Task incompleto: ${task.id}`);
    }
    const paths = task.files.map(safeRelative);
    if (paths.some(path => path.toLowerCase().replaceAll("\\", "/").startsWith("docs/agentstack/"))) {
      throw new Error(`Artefatti del workflow riservati: ${task.id}`);
    }
    if (new Set(paths).size !== task.files.length) throw new Error(`File duplicato nel task: ${task.id}`);
  }
  for (const task of tasks) for (const dep of task.dependsOn) {
    if (!ids.has(dep) || dep === task.id) throw new Error(`Dipendenza non valida: ${task.id} -> ${dep}`);
  }
  const seen = new Set();
  while (seen.size < tasks.length) {
    const ready = tasks.filter(t => !seen.has(t.id) && t.dependsOn.every(d => seen.has(d)));
    if (!ready.length) throw new Error("Ciclo nelle dipendenze della checklist.");
    for (const task of ready) seen.add(task.id);
  }
  const byId = new Map(tasks.map(task => [task.id, task]));
  const dependsOn = (id, ancestor, visited = new Set()) => {
    if (visited.has(id)) return false;
    visited.add(id);
    return byId.get(id).dependsOn.some(dep => dep === ancestor || dependsOn(dep, ancestor, visited));
  };
  for (let i = 0; i < tasks.length; i++) for (let j = i + 1; j < tasks.length; j++) {
    const shared = tasks[i].files.some(file => tasks[j].files.includes(file));
    if (shared && !dependsOn(tasks[i].id, tasks[j].id) && !dependsOn(tasks[j].id, tasks[i].id)) {
      throw new Error(`File condivisi senza dipendenza: ${tasks[i].id}, ${tasks[j].id}`);
    }
  }
  return tasks;
}

export function createProjectGraph(services, checkpointer) {
  const graph = new StateGraph(State);
  const artifact = (s, name) => `docs/agentstack/${s.workflowId ?? "default"}/${name}`;
  graph.addNode("inspectProject", async s => ({ inventory: await services.inspectProject?.(s) ?? null, phase: "inspection" }));
  graph.addNode("draftIdea", async s => {
    const idea = await services.createIdea(s);
    await services.save(s.root, artifact(s, "01-idea.md"), idea);
    return { idea, phase: "idea" };
  });
  graph.addNode("expandSpec", async s => {
    const spec = await services.expandSpec(s);
    await services.save(s.root, artifact(s, "02-spec.md"), spec);
    return { spec, specAttempts: (s.specAttempts ?? 0) + 1, phase: "spec" };
  });
  graph.addNode("specReview", async s => {
    const specIssues = await services.reviewSpec(s);
    await services.save(s.root, artifact(s, "03-spec-review.json"), JSON.stringify(specIssues, null, 2));
    return { specIssues, phase: "spec-review" };
  });
  graph.addNode("specGate", s => {
    const answer = interrupt({ stage: "spec-review", issues: s.specIssues,
      request: "La specifica ha ancora lacune. Approvala esplicitamente o fornisci indicazioni per correggerla." });
    if (answer?.approved === true) return { specIssues: [], phase: "spec-approved-by-user" };
    return { specIssues: [String(answer?.notes ?? "Revisione richiesta")], phase: "spec-revision-requested" };
  });
  graph.addNode("draftChecklist", async s => {
    const tasks = assertTasks(await services.createChecklist(s));
    await services.save(s.root, artifact(s, "04-checklist.json"), JSON.stringify(tasks, null, 2));
    const markdown = ["# Checklist di implementazione", "", ...tasks.flatMap(task => [
      `## [ ] ${task.id}: ${task.title}`,
      `Fase: ${task.phase ?? "implementazione"}`,
      `Dipendenze: ${task.dependsOn.join(", ") || "nessuna"}`,
      `File: ${task.files.join(", ")}`,
      `Descrizione: ${task.description}`,
      `Accettazione: ${task.acceptance}`,
      `Test: ${task.tests.join(", ") || "da definire"}`,
      "",
    ])].join("\n");
    await services.save(s.root, artifact(s, "04-checklist.md"), markdown);
    return { tasks, planAttempts: (s.planAttempts ?? 0) + 1, phase: "checklist" };
  });
  graph.addNode("planReview", async s => {
    const planIssues = await services.reviewChecklist(s);
    await services.save(s.root, artifact(s, "05-plan-review.json"), JSON.stringify(planIssues, null, 2));
    return { planIssues, phase: "plan-review" };
  });
  graph.addNode("planGate", s => {
    const answer = interrupt({ stage: "plan-review", issues: s.planIssues,
      request: "La checklist ha ancora lacune. Approvala esplicitamente o fornisci correzioni." });
    if (answer?.approved === true) return { planIssues: [], phase: "plan-approved-by-user" };
    return { planIssues: [String(answer?.notes ?? "Revisione richiesta")], phase: "plan-revision-requested" };
  });
  graph.addNode("requestApproval", s => {
    const answer = interrupt({ stage: "implementation-approval", root: s.root, tasks: s.tasks,
      request: "Approva questa root e i task prima di qualsiasi implementazione. --allow-tests esegue lo script npm test del progetto: può invocare altri comandi, quindi usalo solo dopo aver verificato quel package.json. --allow-scoped-git limita il commit ai file del task." });
    const approval = { approved: answer?.approved === true, root: answer?.root ?? null,
      allowScopedGit: answer?.allowScopedGit === true, allowTests: answer?.allowTests === true,
      testDir: answer?.testDir ?? "." };
    if (approval.testDir !== ".") safeRelative(approval.testDir);
    if (approval.approved && approval.root !== s.root) throw new Error("La root approvata non coincide con quella del progetto.");
    return { approval, phase: approval.approved ? "approved" : "rejected" };
  });
  graph.addNode("execute", async s => {
    const previous = new Map((s.results ?? []).filter(r => r.ok).map(r => [r.id, r]));
    const ready = [];
    const claimed = new Set();
    for (const task of s.tasks.filter(t => !previous.has(t.id) && t.dependsOn.every(id => previous.has(id)))) {
      const files = task.files ?? [];
      if (files.some(f => claimed.has(f))) continue;
      ready.push(task);
      for (const file of files) claimed.add(file);
      if (ready.length === 2) break;
    }
    if (!ready.length && previous.size !== s.tasks.length) throw new Error("Nessun task eseguibile: dipendenze o errori non risolti.");
    const batch = await Promise.all(ready.map(async task => {
      try { return { id: task.id, ...(await services.executeTask(s, task)), ok: true }; }
      catch (error) { return { id: task.id, ok: false, error: String(error?.message ?? error) }; }
    }));
    if (batch.some(r => r.ok) && s.approval?.allowScopedGit && services.commitBatch) {
      await services.commitBatch(s, batch.filter(r => r.ok));
    }
    const results = [...previous.values(), ...batch];
    await services.save(s.root, artifact(s, "06-execution.json"), JSON.stringify(results, null, 2));
    return { results, executionAttempts: (s.executionAttempts ?? 0) + 1, phase: "implementation" };
  });
  graph.addNode("executionGate", s => {
    const answer = interrupt({ stage: "execution-failed", results: s.results,
      request: "Un task non riesce. Correggi il blocco e autorizza un nuovo tentativo." });
    if (answer?.retry !== true) return { phase: "blocked" };
    return { phase: "retry-approved", executionAttempts: 0, repairNotes: String(answer?.notes ?? "") };
  });
  graph.addNode("verifyCode", async s => {
    const review = await services.verify(s);
    await services.save(s.root, artifact(s, "07-verification.json"), JSON.stringify(review, null, 2));
    return { review, phase: "verification" };
  });
  graph.addNode("verificationGate", s => {
    const answer = interrupt({ stage: "verification-failed", review: s.review,
      request: "La verifica finale non passa. Approva la riapertura dei task o ferma il progetto." });
    return { phase: answer?.retry === true ? "retry-approved" : "blocked",
      repairNotes: String(answer?.notes ?? ""),
      results: answer?.retry === true ? [] : s.results, executionAttempts: 0 };
  });
  graph.addNode("writeDocs", async s => {
    const finalDocs = await services.document(s);
    await services.save(s.root, artifact(s, "08-handoff.md"), finalDocs);
    return { finalDocs, phase: "complete" };
  });

  graph.addEdge(START, "inspectProject");
  graph.addEdge("inspectProject", "draftIdea");
  graph.addEdge("draftIdea", "expandSpec");
  graph.addEdge("expandSpec", "specReview");
  graph.addConditionalEdges("specReview", s => !s.specIssues?.length ? "draftChecklist" : s.specAttempts < 3 ? "expandSpec" : "specGate");
  graph.addConditionalEdges("specGate", s => !s.specIssues?.length ? "draftChecklist" : "expandSpec");
  graph.addEdge("draftChecklist", "planReview");
  graph.addConditionalEdges("planReview", s => !s.planIssues?.length ? "requestApproval" : s.planAttempts < 3 ? "draftChecklist" : "planGate");
  graph.addConditionalEdges("planGate", s => !s.planIssues?.length ? "requestApproval" : "draftChecklist");
  graph.addConditionalEdges("requestApproval", s => s.approval?.approved ? "execute" : END);
  graph.addConditionalEdges("execute", s => s.results?.some(r => !r.ok)
    ? s.executionAttempts < 2 ? "execute" : "executionGate"
    : s.results?.length === s.tasks?.length ? "verifyCode" : "execute");
  graph.addConditionalEdges("executionGate", s => s.phase === "retry-approved" ? "execute" : END);
  graph.addConditionalEdges("verifyCode", s => s.review?.passed ? "writeDocs" : "verificationGate");
  graph.addConditionalEdges("verificationGate", s => s.phase === "retry-approved" ? "execute" : END);
  graph.addEdge("writeDocs", END);
  return graph.compile({ checkpointer });
}

export { assertTasks };
