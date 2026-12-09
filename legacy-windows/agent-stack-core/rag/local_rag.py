"""Offline, per-workspace hybrid RAG index.

The lexical SQLite FTS5/BM25 index remains the exact-term layer.  The optional
BGE-M3 ONNX INT8 layer adds semantic retrieval entirely on CPU: it never calls
the network once its locally pinned model is installed and never touches the
Model Gateway or GPU.  Both layers use the same approved workspace boundary.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort
from filelock import FileLock
from tokenizers import Tokenizer

TEXT_EXTENSIONS = {".md", ".txt", ".py", ".js", ".ts", ".tsx", ".json", ".yaml", ".yml", ".toml", ".csv", ".html", ".css"}
MAX_FILE_BYTES = 2_000_000
CHUNK_CHARS = 1400
OVERLAP_CHARS = 200
EMBEDDING_MODEL_ID = "Teradata/bge-m3@e9e16523b179de1da07f715d5d1ae3027bf2e88c"
EMBEDDING_DIMENSION = 1024
DEFAULT_MODEL_ROOT = Path(r"F:\AI\AgentStack\models\bge-m3-onnx-int8")
IGNORED_PARTS = {".git", ".qwen", ".opencode", ".agentstack", "node_modules", "dist", "build", ".next", ".venv", "venv", "env", "envs", "__pycache__", ".cache", "models", "checkpoints", "output", "outputs", "datasets", "data", "logs", "vendor", "packages"}
SENSITIVE_NAMES = {"id_rsa", "id_ed25519", "credentials", "credentials.json", "secrets.json", "tokens.json"}


def db_path(state_root: Path, workspace: Path) -> Path:
    key = hashlib.sha256(str(workspace.resolve()).lower().encode()).hexdigest()[:16]
    return state_root / f"workspace-{key}.sqlite3"


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    # Readers can continue while an incremental index commits.  The external
    # write lock below prevents two indexers from wasting CPU on the same root.
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=5000")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("CREATE TABLE IF NOT EXISTS documents(path TEXT PRIMARY KEY, digest TEXT NOT NULL, mtime_ns INTEGER NOT NULL)")
    con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(path UNINDEXED, ordinal UNINDEXED, content)")
    con.execute("CREATE TABLE IF NOT EXISTS embeddings(path TEXT NOT NULL, ordinal INTEGER NOT NULL, content_digest TEXT NOT NULL, vector BLOB NOT NULL, PRIMARY KEY(path, ordinal))")
    con.execute("CREATE TABLE IF NOT EXISTS rag_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    return con


def chunks(text: str) -> list[str]:
    clean = re.sub(r"\r\n?", "\n", text).strip()
    if not clean:
        return []
    result: list[str] = []
    start = 0
    while start < len(clean):
        end = min(len(clean), start + CHUNK_CHARS)
        if end < len(clean):
            boundary = clean.rfind("\n", start + 500, end)
            if boundary > start: end = boundary
        result.append(clean[start:end].strip())
        if end >= len(clean): break
        start = max(end - OVERLAP_CHARS, start + 1)
    return result


def index_workspace(workspace: Path, state_root: Path) -> dict[str, int]:
    workspace = workspace.resolve()
    con = connect(db_path(state_root, workspace))
    indexed = skipped = removed = 0
    seen: set[str] = set()
    for current, directories, names in os.walk(workspace, topdown=True, followlinks=False):
        current_path = Path(current)
        # A junction can look like a directory on Windows; never let a RAG
        # scan cross a link boundary even when os.walk was asked not to follow.
        directories[:] = [name for name in directories if name.lower() not in IGNORED_PARTS and not (current_path / name).is_symlink()]
        for name in names:
            file = current_path / name
            lowered = name.lower()
            if lowered in SENSITIVE_NAMES or lowered == ".env" or lowered.startswith(".env.") or file.suffix.lower() not in TEXT_EXTENSIONS:
                continue
            try:
                if not file.is_file() or file.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            relative = file.relative_to(workspace).as_posix()
            seen.add(relative)
            data = file.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            row = con.execute("SELECT digest FROM documents WHERE path=?", (relative,)).fetchone()
            if row and row[0] == digest:
                skipped += 1
                continue
            text = data.decode("utf-8", errors="replace")
            con.execute("DELETE FROM chunks WHERE path=?", (relative,))
            con.execute("DELETE FROM embeddings WHERE path=?", (relative,))
            for ordinal, part in enumerate(chunks(text)):
                con.execute("INSERT INTO chunks(path,ordinal,content) VALUES(?,?,?)", (relative, ordinal, part))
            con.execute("INSERT INTO documents(path,digest,mtime_ns) VALUES(?,?,?) ON CONFLICT(path) DO UPDATE SET digest=excluded.digest,mtime_ns=excluded.mtime_ns", (relative, digest, file.stat().st_mtime_ns))
            indexed += 1
            # A large reference project must stay observable and recoverable.
            # WAL readers remain available; periodic commits prevent an initial
            # scan from retaining hundreds of MB until the final file.
            if indexed % 200 == 0:
                con.commit()
    for (relative,) in con.execute("SELECT path FROM documents"):
        if relative not in seen:
            con.execute("DELETE FROM documents WHERE path=?", (relative,))
            con.execute("DELETE FROM chunks WHERE path=?", (relative,))
            con.execute("DELETE FROM embeddings WHERE path=?", (relative,))
            removed += 1
    con.commit()
    result = {"indexed": indexed, "unchanged": skipped, "removed": removed, "documents": con.execute("SELECT count(*) FROM documents").fetchone()[0], "chunks": con.execute("SELECT count(*) FROM chunks").fetchone()[0]}
    con.close()
    return result


class BgeM3CpuEmbedder:
    """Small direct ONNX Runtime wrapper; intentionally CPU-only."""

    def __init__(self, model_root: Path = DEFAULT_MODEL_ROOT) -> None:
        model_path = model_root / "onnx" / "model_int8.onnx"
        tokenizer_path = model_root / "tokenizer.json"
        if not model_path.is_file() or not tokenizer_path.is_file():
            raise RuntimeError("BGE-M3 ONNX INT8 is not installed locally")
        self.tokenizer = Tokenizer.from_file(str(tokenizer_path))
        self.tokenizer.enable_truncation(max_length=8192)
        self.session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        if self.session.get_providers() != ["CPUExecutionProvider"]:
            raise RuntimeError("BGE-M3 must use only CPUExecutionProvider")

    def embed(self, texts: list[str], batch_size: int = 8) -> np.ndarray:
        batches: list[np.ndarray] = []
        for start in range(0, len(texts), batch_size):
            encoded = self.tokenizer.encode_batch(texts[start:start + batch_size])
            width = max(len(item.ids) for item in encoded)
            ids = np.zeros((len(encoded), width), dtype=np.int64)
            mask = np.zeros((len(encoded), width), dtype=np.int64)
            for index, item in enumerate(encoded):
                ids[index, :len(item.ids)] = item.ids
                mask[index, :len(item.attention_mask)] = item.attention_mask
            vector = self.session.run(["sentence_embedding"], {"input_ids": ids, "attention_mask": mask})[0].astype(np.float32)
            vector /= np.maximum(np.linalg.norm(vector, axis=1, keepdims=True), 1e-12)
            batches.append(vector)
        return np.concatenate(batches, axis=0) if batches else np.empty((0, EMBEDDING_DIMENSION), dtype=np.float32)


@lru_cache(maxsize=1)
def cpu_embedder() -> BgeM3CpuEmbedder:
    """One warm CPU model per long-lived RAG process, never shared with GPU."""
    return BgeM3CpuEmbedder()


def index_semantic_workspace(workspace: Path, state_root: Path, model_root: Path = DEFAULT_MODEL_ROOT) -> dict[str, int]:
    """Create/update BGE-M3 vectors after the lexical index exists."""
    workspace = workspace.resolve()
    lock_path = str(db_path(state_root, workspace)) + ".write.lock"
    with FileLock(lock_path, timeout=600):
        index_workspace(workspace, state_root)
        con = connect(db_path(state_root, workspace))
        saved_model = con.execute("SELECT value FROM rag_meta WHERE key='embedding_model'").fetchone()
        if saved_model and saved_model[0] != EMBEDDING_MODEL_ID:
            con.execute("DELETE FROM embeddings")
        rows = con.execute("SELECT path,ordinal,content FROM chunks ORDER BY path,ordinal").fetchall()
        pending: list[tuple[str, int, str, str]] = []
        unchanged = 0
        for path, ordinal, content in rows:
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
            current = con.execute("SELECT content_digest FROM embeddings WHERE path=? AND ordinal=?", (path, ordinal)).fetchone()
            if current and current[0] == digest:
                unchanged += 1
            else:
                pending.append((path, ordinal, content, digest))
        if pending:
            embedder = cpu_embedder() if model_root == DEFAULT_MODEL_ROOT else BgeM3CpuEmbedder(model_root)
            # Keep a large project bounded on CPU/RAM.  A whole repository can
            # have tens of thousands of chunks; passing all of them to the ONNX
            # tokenizer at once is needlessly fragile and delays recoverability.
            for start in range(0, len(pending), 64):
                batch = pending[start:start + 64]
                vectors = embedder.embed([item[2] for item in batch])
                for (path, ordinal, _content, digest), vector in zip(batch, vectors, strict=True):
                    con.execute("INSERT INTO embeddings(path,ordinal,content_digest,vector) VALUES(?,?,?,?) ON CONFLICT(path,ordinal) DO UPDATE SET content_digest=excluded.content_digest,vector=excluded.vector", (path, ordinal, digest, vector.astype("<f4").tobytes()))
                if (start // 64 + 1) % 4 == 0:
                    con.commit()
        con.execute("DELETE FROM embeddings WHERE (path,ordinal) NOT IN (SELECT path,ordinal FROM chunks)")
        con.execute("INSERT INTO rag_meta(key,value) VALUES('embedding_model',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (EMBEDDING_MODEL_ID,))
        con.commit()
        count = con.execute("SELECT count(*) FROM embeddings").fetchone()[0]
        con.close()
        return {"embedded": len(pending), "unchanged": unchanged, "vectors": count, "dimension": EMBEDDING_DIMENSION}


def search_hybrid(workspace: Path, state_root: Path, query: str, limit: int = 6, model_root: Path = DEFAULT_MODEL_ROOT) -> list[dict[str, Any]]:
    """Merge lexical and semantic ranked candidates with reciprocal-rank fusion."""
    if not query or len(query) > 1000:
        raise ValueError("query must contain 1-1000 characters")
    con = connect(db_path(state_root, workspace.resolve()))
    vector_rows = con.execute("SELECT path,ordinal,vector FROM embeddings").fetchall()
    if not vector_rows:
        con.close()
        raise RuntimeError("semantic index is empty; run semantic indexing first")
    query_vector = (cpu_embedder() if model_root == DEFAULT_MODEL_ROOT else BgeM3CpuEmbedder(model_root)).embed([query])[0]
    candidates: dict[tuple[str, int], dict[str, Any]] = {}
    for rank, item in enumerate(search(workspace, state_root, query, limit=48), start=1):
        key = (item["path"], item["chunk"])
        candidates[key] = {**item, "lexical_rank": rank}
    matrix = np.stack([np.frombuffer(row[2], dtype="<f4") for row in vector_rows])
    similarities = matrix @ query_vector
    for position in np.argsort(-similarities)[:48]:
        path, ordinal, _raw = vector_rows[int(position)]
        key = (path, ordinal)
        row = con.execute("SELECT content FROM chunks WHERE path=? AND ordinal=?", key).fetchone()
        if row is None:
            continue
        item = candidates.setdefault(key, {"path": path, "chunk": ordinal, "content": row[0][:1800]})
        item["semantic_rank"] = int(position) + 1
        item["semantic_score"] = round(float(similarities[int(position)]), 4)
    for item in candidates.values():
        # Reciprocal-rank fusion makes the two score scales comparable.
        item["hybrid_score"] = round(sum(1 / (60 + item[key]) for key in ("lexical_rank", "semantic_rank") if key in item), 6)
        item.pop("lexical_rank", None)
        item.pop("semantic_rank", None)
    result = sorted(candidates.values(), key=lambda item: item["hybrid_score"], reverse=True)[:max(1, min(limit, 12))]
    con.close()
    return result


def search(workspace: Path, state_root: Path, query: str, limit: int = 6) -> list[dict[str, Any]]:
    if not query or len(query) > 1000: raise ValueError("query must contain 1-1000 characters")
    con = connect(db_path(state_root, workspace.resolve()))
    terms = re.findall(r"[\wÀ-ÿ]{2,}", query)
    if not terms: return []
    expression = " OR ".join(f'"{term}"' for term in terms[:20])
    rows = con.execute("SELECT path,ordinal,content,bm25(chunks) AS score FROM chunks WHERE chunks MATCH ? ORDER BY score LIMIT ?", (expression, max(1, min(limit, 12)))).fetchall()
    result = [{"path": path, "chunk": ordinal, "score": round(float(score), 4), "content": content[:1800]} for path, ordinal, content, score in rows]
    con.close()
    return result


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["index", "semantic-index", "search", "hybrid-search"])
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--state-root", required=True, type=Path)
    parser.add_argument("--query")
    args = parser.parse_args()
    if args.command == "index": output: Any = index_workspace(args.workspace, args.state_root)
    elif args.command == "semantic-index": output = index_semantic_workspace(args.workspace, args.state_root)
    elif args.command == "search": output = search(args.workspace, args.state_root, args.query or "")
    else: output = search_hybrid(args.workspace, args.state_root, args.query or "")
    print(json.dumps(output, ensure_ascii=False))
