"""Negative network policy tests plus an actual stdio MCP/public-page probe."""
import asyncio
import json
from pathlib import Path
import socket
import sys
from unittest.mock import patch
from mcp import ClientSession, StdioServerParameters, stdio_client
from scrapling_scoped import public_target

for url in ('file:///C:/Windows/win.ini', 'http://localhost/', 'http://127.0.0.1:18000/',
            'http://user:pass@example.com', 'http://169.254.169.254/', 'http://[::1]/',
            'http://2130706433/', 'http://0x7f000001/', 'https://example.com:8443/'):
    try:
        public_target(url)
    except (ValueError, socket.gaierror):
        pass
    else:
        raise AssertionError(f"Unsafe URL accepted: {url}")
with patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('127.0.0.1', 443))]):
    try:
        public_target('https://public-looking.example/')
    except ValueError:
        pass
    else:
        raise AssertionError('Private DNS answer accepted')
with patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]):
    assert public_target('https://example.com/a#frag') == ('https://example.com/a', 'example.com:443:93.184.216.34')
print('Public-URL policy and pinned resolution: PASS')

async def main():
    params = StdioServerParameters(command=sys.executable, args=['-B', str(Path(__file__).with_name('scrapling_scoped.py'))])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            result = await client.list_tools()
            assert [tool.name for tool in result.tools] == ['read_web_page']
            denied = await client.call_tool('read_web_page', {'url': 'http://127.0.0.1/'})
            assert denied.is_error
            response = await client.call_tool('read_web_page', {'url': 'https://example.com/'})
            assert not response.is_error, response
            content = '\n'.join(item.text for item in response.content if hasattr(item, 'text'))
            assert 'Example Domain' in content, content[:1000]
            print('MCP initialize/list_tools, localhost denial and public web GET: PASS')

asyncio.run(main())
