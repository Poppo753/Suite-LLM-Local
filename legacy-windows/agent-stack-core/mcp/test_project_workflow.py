"""Smoke test the real stdio MCP transport without starting a second model job."""
import asyncio
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters, stdio_client
from project_workflow_scoped import approved_root


async def main() -> None:
    server = Path(__file__).with_name("project_workflow_scoped.py")
    params = StdioServerParameters(command=sys.executable, args=["-B", str(server)])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            names = [tool.name for tool in (await client.list_tools()).tools]
            assert names == ["start_project_workflow", "get_project_workflow_status"], names
            denied = await client.call_tool("start_project_workflow", {
                "root": "C:\\Windows", "objective": "Create a local website project"})
            assert denied.is_error, denied
            status = await client.call_tool("get_project_workflow_status", {"workflow_id": "live-smoke-20260926"})
            assert not status.is_error, status
            assert "live-smoke-20260926" in str(status), status
            print("Project Workflow MCP tools, policy denial and checkpoint status: PASS")


assert approved_root(r"F:\AI\AgentStack\workspaces\handoff-e2e-20260901").is_dir()
asyncio.run(main())
