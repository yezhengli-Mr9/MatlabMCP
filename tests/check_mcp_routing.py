"""Fork-only stdio smoke test using a stand-in for the MATLAB Engine API."""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ENGINE_FIXTURE = """
from pathlib import Path

class EngineError(Exception):
    pass

class MatlabExecutionError(Exception):
    pass

class Workspace:
    def __init__(self, value):
        self.marker = value

    def __getitem__(self, name):
        if not isinstance(name, str):
            raise TypeError("variable name must be string")
        if name != "marker":
            raise MatlabExecutionError(name)
        return self.marker

class MatlabEngine:
    def __init__(self, value):
        self.workspace = Workspace(value)

    def exist(self, name, kind):
        assert kind == "var"
        return int(name == "marker")

    def run(self, filename, nargout):
        _, value = Path(filename).read_text().strip().removesuffix(";").split(" = ")
        self.workspace.marker = int(value)

def find_matlab():
    return ("AgentC", "AgentA", "AgentB")

def connect_matlab(name):
    return MatlabEngine({"AgentA": 1, "AgentB": 2, "AgentC": 3}[name])
"""

SERVER = str(Path(__file__).resolve().parents[1] / "main.py")


async def check_session(name, marker, fixture_dir):
    params = StdioServerParameters(
        command=sys.executable,
        args=[SERVER, "--matlab-session", name],
        env={"PYTHONPATH": fixture_dir},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            initial = await session.call_tool("getVariable", {"variable_name": "marker"})
            assert json.loads(initial.content[0].text)["value"] == marker
            updated = await session.call_tool("runMatlabCode", {"code": f"marker = {marker * 10};"})
            assert json.loads(updated.content[0].text)["status"] == "success"
            final = await session.call_tool("getVariable", {"variable_name": "marker"})
            assert json.loads(final.content[0].text)["value"] == marker * 10
            missing = await session.call_tool("getVariable", {"variable_name": "other_marker"})
            assert json.loads(missing.content[0].text)["error_type"] == "KeyError"


async def main(fixture_dir):
    await asyncio.gather(
        *(check_session(name, index, fixture_dir) for index, name in enumerate(("AgentA", "AgentB", "AgentC"), 1))
    )
    print("Three concurrent stdio MCP servers read and updated their assigned workspace.")


with tempfile.TemporaryDirectory() as fixture_dir:
    package = Path(fixture_dir, "matlab")
    package.mkdir()
    (package / "engine.py").write_text(ENGINE_FIXTURE, encoding="utf-8")
    asyncio.run(asyncio.wait_for(main(fixture_dir), timeout=30))
    for args, message in (([], "Multiple shared MATLAB sessions"), (["--matlab-session", "Unknown"], "No shared MATLAB session named 'Unknown'")):
        result = subprocess.run(
            [sys.executable, SERVER, *args],
            env={**os.environ, "PYTHONPATH": fixture_dir},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 1 and not result.stdout and message in result.stderr, result
    print("Ambiguous and unknown targets failed before sending MCP output.")
