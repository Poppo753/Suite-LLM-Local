"""Native resource retrieval and scoped MCP positive/negative checks."""
import asyncio
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters, stdio_client

async def main():
    params = StdioServerParameters(command=sys.executable, args=['-B', str(Path(__file__).with_name('opendesign_scoped.py'))])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            assert {t.name for t in (await client.list_tools()).tools} == {'search_design_resources', 'read_design_resource'}
            for uri in ('file:///C:/Windows/win.ini', 'od://projects/x/file.txt', 'od://skills/../../config/SKILL.md'):
                denied = await client.call_tool('read_design_resource', {'uri': uri})
                assert denied.is_error, uri
            found = await client.call_tool('search_design_resources', {'kind': 'design-system'})
            assert not found.is_error, found
            data = found.structured_content
            assert data['total'] > 0, data
            selected = data['matches'][0]['uri']
            result = await client.call_tool('read_design_resource', {'uri': selected})
            assert not result.is_error, result
            assert len(result.structured_content['content']) > 100
            print('OpenDesign native catalog/resource and scoped MCP denial PASS:', selected)

if __name__ == '__main__':
    asyncio.run(main())
