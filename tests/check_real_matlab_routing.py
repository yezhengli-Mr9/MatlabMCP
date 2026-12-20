"""Verify three disposable R2026b engines using real MCP stdio clients."""

import asyncio
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

import matlab.engine
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

prefix = 'MatlabMCPReal' + uuid.uuid4().hex[:8]
names = tuple(prefix + suffix for suffix in 'ABC')
server = str(Path('main.py').resolve())


def setup(name, value):
    owner = matlab.engine.start_matlab('-nodesktop -nosplash')
    try:
        owner.eval(f"matlab.engine.shareEngine('{name}');", nargout=0)
        owner.workspace['routing_marker'] = value
        return owner
    except BaseException:
        owner.quit()
        raise


async def test_mcp(name, initial):
    params = StdioServerParameters(
        command=sys.executable,
        args=[server, '--matlab-session', name],
        env={'PYTHONPATH': os.environ['PYTHONPATH']},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            before = await session.call_tool('getVariable', {'variable_name': 'routing_marker'})
            assert json.loads(before.content[0].text)['value'] == initial, before
            updated = await session.call_tool('runMatlabCode', {'code': 'routing_marker = routing_marker * 10;'})
            assert json.loads(updated.content[0].text)['status'] == 'success', updated
            after = await session.call_tool('getVariable', {'variable_name': 'routing_marker'})
            assert json.loads(after.content[0].text)['value'] == initial * 10, after
            missing = await session.call_tool('getVariable', {'variable_name': 'routing_unknown_marker'})
            assert json.loads(missing.content[0].text)['error_type'] == 'KeyError', missing


async def verify_all():
    await asyncio.gather(*(test_mcp(name, i) for i, name in enumerate(names, 1)))


engines = []
try:
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(setup, name, float(i)) for i, name in enumerate(names, 1)]
        concurrent.futures.wait(futures)
        engines = [future.result() for future in futures if future.exception() is None]
        for future in futures:
            if future.exception() is not None:
                raise future.exception()
        print('Three disposable MATLAB sessions shared', flush=True)
        asyncio.run(asyncio.wait_for(verify_all(), timeout=120))
        markers = tuple(engine.workspace['routing_marker'] for engine in engines)
        assert markers == (10.0, 20.0, 30.0), markers
        print('Real MATLAB via MCP: independent reads, writes and rereads:', markers, flush=True)
        for args, message in (([], 'Multiple shared MATLAB sessions'), (['--matlab-session', prefix + 'Missing'], 'No shared MATLAB session named')):
            result = subprocess.run([sys.executable, server, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
            assert result.returncode == 1 and not result.stdout and message in result.stderr, result
        print('Real MATLAB via MCP: ambiguous and missing targets rejected at startup', flush=True)
finally:
    for engine in engines:
        engine.quit()
