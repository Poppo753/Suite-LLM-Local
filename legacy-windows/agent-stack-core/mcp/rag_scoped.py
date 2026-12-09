"""Scoped MCP facade for the offline workspace RAG index."""
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "rag"))
from local_rag import index_semantic_workspace, search_hybrid  # noqa: E402
from watch_state import claim_for_search, complete, is_dirty  # noqa: E402

NODE = r"C:\Program Files\nodejs\node.exe"
POLICY = ROOT / "security" / "workspace-policy.mjs"
POLICY_JSON = ROOT / "security" / "workspace-policy.json"
STATE = Path(r"F:\AI\AgentStack\rag")

def policy_check(kind: str, raw: str) -> bool:
    check = subprocess.run([NODE, str(POLICY), kind, raw], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return check.returncode == 0

def approved_workspace(raw: str) -> Path:
    if not isinstance(raw, str): raise ToolError("workspace must be an approved absolute path")
    path = Path(raw)
    if not policy_check("--check-rag-root", raw) or not path.is_dir(): raise ToolError("workspace is not an approved RAG root")
    return path

def approved_read_file(raw: str) -> Path:
    if not isinstance(raw, str) or len(raw) > 1000: raise ToolError("path must be an approved absolute file path")
    path = Path(raw)
    if not policy_check("--check-read-path", raw) or not path.is_file() or path.stat().st_size > 2_000_000:
        raise ToolError("file is outside read roots, protected, unsupported, or too large")
    if path.suffix.lower() not in {".md", ".txt", ".py", ".js", ".ts", ".tsx", ".json", ".yaml", ".yml", ".toml", ".csv", ".html", ".css", ".xml", ".ini", ".cfg"}:
        raise ToolError("only approved text and configuration files can be read")
    return path

def reference_library_roots() -> list[Path]:
    """Return RAG roots that belong to a read-only library, not work output."""
    try:
        policy = json.loads(POLICY_JSON.read_text(encoding="utf-8-sig"))
        read_roots = [Path(value).resolve() for value in policy["readRoots"]]
        write_roots = [Path(value).resolve() for value in policy["writeRoots"]]
        candidates = [Path(value) for value in policy["ragRoots"]]
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise ToolError("cannot load approved RAG library roots") from error
    result: list[Path] = []
    for candidate in candidates:
        resolved = candidate.resolve()
        if not approved_workspace(str(resolved)):
            continue
        in_read = any(resolved.is_relative_to(root) for root in read_roots)
        in_write = any(resolved.is_relative_to(root) for root in write_roots)
        if in_read and not in_write:
            result.append(resolved)
    return result

async def index_local_workspace(workspace: str) -> dict[str, int]:
    """Index approved text/code files with BM25 plus BGE-M3 semantic vectors. Local-only CPU; no network, GPU, shell, or files outside the workspace."""
    return await asyncio.to_thread(index_semantic_workspace, approved_workspace(workspace), STATE)

async def read_local_file(path: str, max_chars: int = 30000) -> dict[str, Any]:
    """Read a text/configuration file in an approved write or read-only root. Never writes, executes, reads secrets, or follows links."""
    if type(max_chars) is not int or not 1 <= max_chars <= 100000:
        raise ToolError("max_chars must be 1-100000")
    def run() -> dict[str, Any]:
        source = approved_read_file(path)
        text = source.read_text(encoding="utf-8", errors="replace")
        return {"path": str(source), "content": text[:max_chars], "truncated": len(text) > max_chars}
    return await asyncio.to_thread(run)

def flush_dirty_workspace(workspace: Path) -> bool:
    """Synchronously catch up only changed files when a search needs freshness."""
    claimed, active, last_change = claim_for_search(workspace)
    if claimed:
        try:
            result = index_semantic_workspace(workspace, STATE)
        except Exception as error:
            complete(workspace, last_change, error=str(error))
            raise
        complete(workspace, last_change, result=result)
        return True
    if active:
        deadline = time.monotonic() + 30
        while is_dirty(workspace) and time.monotonic() < deadline:
            time.sleep(.1)
    return False

async def search_local_knowledge(workspace: str, query: str, limit: int = 6) -> dict[str, Any]:
    """Retrieve cited workspace chunks using hybrid BM25 plus BGE-M3 CPU vectors. Run index_local_workspace first or after source changes."""
    if not isinstance(query, str) or not query.strip(): raise ToolError("query is required")
    workspace_path = approved_workspace(workspace)
    refreshed = await asyncio.to_thread(flush_dirty_workspace, workspace_path)
    return {"retrieval": "hybrid-bm25-bge-m3-cpu", "freshness_flush": refreshed, "results": await asyncio.to_thread(search_hybrid, workspace_path, STATE, query, limit)}

async def search_reference_library(query: str, limit: int = 8) -> dict[str, Any]:
    """Search the approved read-only project library across its registered project roots. It never writes source files or reads protected/sensitive paths."""
    if not isinstance(query, str) or not query.strip():
        raise ToolError("query is required")
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ToolError("limit must be 1-20")
    roots = reference_library_roots()
    pending: list[str] = []
    merged: list[dict[str, Any]] = []
    for root in roots:
        # Library roots are independent.  Never turn a simple research query
        # into a synchronous first-time index of every project; the watcher
        # catches them up in the background and already-ready projects remain
        # immediately useful.
        if await asyncio.to_thread(is_dirty, root):
            pending.append(str(root))
            continue
        try:
            items = await asyncio.to_thread(search_hybrid, root, STATE, query, limit)
        except RuntimeError as error:
            if "semantic index is empty" in str(error):
                continue
            raise
        for item in items:
            merged.append({"project_root": str(root), **item})
    merged.sort(key=lambda item: item.get("score", 0), reverse=True)
    return {"retrieval": "hybrid-bm25-bge-m3-cpu", "searched_roots": [str(root) for root in roots], "pending_index_roots": pending, "results": merged[:limit]}

def build_server():
    server = MCPServer("LocalRagScoped", version="1.0.0")
    for tool in (index_local_workspace, search_local_knowledge, search_reference_library, read_local_file):
        server.add_tool(tool, structured_output=True, annotations=ToolAnnotations(readOnlyHint=tool in (search_local_knowledge, search_reference_library, read_local_file), destructiveHint=False, idempotentHint=False, openWorldHint=False))
    return server

if __name__ == "__main__": build_server().run()
