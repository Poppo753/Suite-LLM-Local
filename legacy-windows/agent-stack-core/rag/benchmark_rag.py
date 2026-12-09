"""Repeatable local RAG retrieval benchmark.

It compares lexical BM25 with the installed hybrid BM25+BGE-M3 CPU search.
Expected documents are curated by a human from an approved workspace; it does
not ask an LLM to grade its own answers.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path
from typing import Any, Callable

from local_rag import index_semantic_workspace, search, search_hybrid


def evaluate(name: str, finder: Callable[[str, int], list[dict[str, Any]]], cases: list[dict[str, Any]], limit: int) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for case in cases:
        started = time.perf_counter()
        results = finder(case["query"], limit)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        paths = [str(item["path"]) for item in results]
        expected = set(case["expected"])
        rank = next((index + 1 for index, path in enumerate(paths) if path in expected), None)
        rows.append({"id": case["id"], "type": case["type"], "expected": sorted(expected), "returned": paths, "rank": rank, "latency_ms": elapsed_ms})
    def metrics(group: list[dict[str, Any]]) -> dict[str, float | int]:
        hits = [row for row in group if row["rank"] is not None]
        precision = [sum(path in row["expected"] for path in row["returned"][:3]) / 3 for row in group]
        latencies = sorted(row["latency_ms"] for row in group)
        return {
            "cases": len(group),
            "recall_at_5": round(len(hits) / len(group), 4) if group else 0,
            "mrr_at_5": round(sum(1 / row["rank"] for row in hits) / len(group), 4) if group else 0,
            "precision_at_3": round(sum(precision) / len(group), 4) if group else 0,
            "avg_latency_ms": round(statistics.mean(latencies), 1) if latencies else 0,
            "p95_latency_ms": round(latencies[max(0, int(len(latencies) * .95) - 1)], 1) if latencies else 0,
        }
    return {"engine": name, "all": metrics(rows), "lexical": metrics([row for row in rows if row["type"] == "lexical"]), "semantic": metrics([row for row in rows if row["type"] == "semantic"]), "cases": rows}


def markdown(report: dict[str, Any]) -> str:
    lines = ["# Benchmark RAG locale", "", f"Workspace: `{report['workspace']}`", f"Casi: {report['case_count']}; top-k: {report['limit']}", "", "| Motore | Recall@5 | MRR@5 | Precision@3 | Media ms | P95 ms |", "|---|---:|---:|---:|---:|---:|"]
    for engine in report["engines"]:
        metric = engine["all"]
        lines.append(f"| {engine['engine']} | {metric['recall_at_5']:.1%} | {metric['mrr_at_5']:.1%} | {metric['precision_at_3']:.1%} | {metric['avg_latency_ms']:.1f} | {metric['p95_latency_ms']:.1f} |")
    lines.extend(["", "## Dettaglio per tipo", ""])
    for engine in report["engines"]:
        for kind in ("lexical", "semantic"):
            metric = engine[kind]
            lines.append(f"- **{engine['engine']} / {kind}:** Recall@5 {metric['recall_at_5']:.1%}; MRR@5 {metric['mrr_at_5']:.1%}; media {metric['avg_latency_ms']:.1f} ms.")
    lines.extend(["", "## Interpretazione", "", "Questo test misura retrieval, non la qualità della risposta del modello chat. I casi sono legati alla presente workspace di handoff; per decidere un reranker occorrono almeno 25-30 domande tratte da documenti di lavoro reali e più vari.", ""])
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--state-root", required=True, type=Path)
    parser.add_argument("--cases", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise SystemExit("benchmark cases must be a non-empty JSON array")
    index_semantic_workspace(args.workspace, args.state_root)
    engines = [
        evaluate("bm25", lambda query, limit: search(args.workspace, args.state_root, query, limit), cases, args.limit),
        evaluate("hybrid-bm25-bge-m3-cpu", lambda query, limit: search_hybrid(args.workspace, args.state_root, query, limit), cases, args.limit),
    ]
    report = {"workspace": str(args.workspace.resolve()), "case_count": len(cases), "limit": args.limit, "engines": engines}
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    json_path = args.output_dir / f"rag-benchmark-{stamp}.json"
    md_path = args.output_dir / f"rag-benchmark-{stamp}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(markdown(report), encoding="utf-8")
    print(json.dumps({"json": str(json_path), "markdown": str(md_path), "engines": [{item["engine"]: item["all"]} for item in engines]}, ensure_ascii=False))
