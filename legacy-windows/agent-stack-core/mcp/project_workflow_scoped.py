"""Narrow OpenClaw entry point for the checkpointed LangGraph project workflow.

The MCP can start planning only inside an already approved write root and read
workflow status. It has no tool that approves implementation or runs commands.
"""

import json
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

REPO = Path(__file__).resolve().parents[1]
NODE = Path(r"C:\Program Files\nodejs\node.exe")
CLI = REPO / "workflows" / "project" / "src" / "cli.mjs"
POLICY = REPO / "security" / "workspace-policy.json"
STATE = Path(r"F:\AI\AgentStack\state\project-workflow-runs")
ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


def approved_root(raw: str) -> Path:
    if not isinstance(raw, str) or len(raw) > 1000:
        raise ToolError("root must be an approved absolute project directory")
    root = Path(raw)
    if not root.is_absolute() or not root.is_dir() or root.is_symlink():
        raise ToolError("root must be an existing, non-linked directory")
    try:
        policy = json.loads(POLICY.read_text(encoding="utf-8-sig"))
        allowed = any(root.resolve() == Path(item).resolve() for item in policy["writeRoots"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ToolError("cannot validate workspace policy") from error
    if not allowed:
        raise ToolError("root is not an approved write root")
    return root


async def start_project_workflow(root: str, objective: str, kind: str = "project") -> dict[str, Any]:
    """Start the 8-stage project graph in an already approved workspace. It pauses before any implementation; this tool cannot approve it."""
    project = approved_root(root)
    if not isinstance(objective, str) or not 10 <= len(objective.strip()) <= 20000:
        raise ToolError("objective must contain 10-20000 characters")
    if kind not in ("project", "implementation"):
        raise ToolError("kind must be project or implementation")
    workflow_id = "project-" + uuid.uuid4().hex[:16]
    STATE.mkdir(parents=True, exist_ok=True)
    log_path = STATE / f"{workflow_id}.log"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    with log_path.open("xb") as log:
        try:
            process = subprocess.Popen(
                [str(NODE), str(CLI), "start", "--id", workflow_id, "--root", str(project),
                 "--kind", kind, "--objective-stdin"],
                cwd=str(REPO / "workflows" / "project"), stdin=subprocess.PIPE,
                stdout=log, stderr=subprocess.STDOUT, creationflags=flags,
                close_fds=True,
            )
            process.stdin.write(objective.encode("utf-8"))
            process.stdin.close()
        except (OSError, ValueError) as error:
            raise ToolError(f"workflow runner could not start: {error}") from error
    return {"id": workflow_id, "root": str(project), "pid": process.pid,
            "status": "planning", "log": str(log_path),
            "note": "Review the artifacts and approve implementation manually via the workflow CLI."}


async def get_project_workflow_status(workflow_id: str) -> dict[str, Any]:
    """Read a LangGraph workflow checkpoint. Does not approve, write, or execute project tasks."""
    if not isinstance(workflow_id, str) or not ID_PATTERN.fullmatch(workflow_id):
        raise ToolError("invalid workflow ID")
    result = subprocess.run(
        [str(NODE), str(CLI), "status", "--id", workflow_id],
        cwd=str(REPO / "workflows" / "project"), stdin=subprocess.DEVNULL,
        capture_output=True, text=True, timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        raise ToolError("cannot read workflow status")
    return json.loads(result.stdout)


def build_server() -> MCPServer:
    server = MCPServer("ProjectWorkflowScoped", version="1.0.0")
    server.add_tool(start_project_workflow, structured_output=True,
                    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                                idempotentHint=False, openWorldHint=False))
    server.add_tool(get_project_workflow_status, structured_output=True,
                    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                                idempotentHint=True, openWorldHint=False))
    return server


if __name__ == "__main__":
    build_server().run()
