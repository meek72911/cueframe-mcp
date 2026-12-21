"""Official MCP Python client vs real stdio server; local fixture substitutes for Isocast."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent
FIXTURE = '''#!/usr/bin/env python3
import json, os, pathlib, sys
args = sys.argv[1:]
assert args[:2] == ["--engine", "local"]
assert args[-1] == "--json"
assert "ISOCAST_ENGINE" not in os.environ
state = pathlib.Path(__file__).with_suffix(".preview")
preview = state.read_text() if state.is_file() else None
match args[2:-1]:
    case ["status"]:
        data = {"state":"idle","daemon":{"pid":1},"scene":"camera","preview":preview,"secret":"Do not return"}
    case ["get"]:
        data = {"setup":{"scenes":[{"id":"camera","name":"private label"},{"id":"be-right-back"}]}}
    case ["devices"]:
        data = {"microphones":[{"id":"secret-id","name":"private mic", "default":True}],"windows":[{"name":"secret"}]}
    case ["preview", "be-right-back", "--canvas", "main"]:
        state.write_text("be-right-back")
        data = {"scene":"camera","preview":"be-right-back","canvas":"main"}
    case _:
        raise SystemExit(9)
print(json.dumps(data))
'''


async def check(exe):
    opts = StdioServerParameters(command=sys.executable, args=[
        str(ROOT / "cueframe_control.py"), "--isocast", str(exe),
    ], env=dict(os.environ, ISOCAST_ENGINE="not-local"))
    async with stdio_client(opts) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            tools = {t.name for t in (await client.list_tools()).tools}
            assert tools == {"check_microphone_presence", "get_studio_health", "list_native_scenes", "stage_preview"}
            print("PASS official client initialized, discovered four exact tools")

            async def call(tool, args=None):
                result = await client.call_tool(tool, args or {})
                assert not result.isError, result
                return result.structuredContent

            assert (await call("get_studio_health"))["program_scene_id"] == "camera"
            assert (await call("list_native_scenes"))["scene_ids"] == ["camera", "be-right-back"]
            assert await call("check_microphone_presence") == {
                "ok": True, "device_count": 1, "default_detected": True, "signal_measured": False}
            print("PASS status, scene list and mic presence; private labels and environment targets omitted")
            for bad in ("--clear", "not-listed", "/arbitrary/path"):
                assert (await call("stage_preview", {"scene_id": bad}))["ok"] is False
                assert not exe.with_suffix(".preview").exists()
            assert (await client.call_tool("start_stream", {})).isError
            print("PASS flags, unknown scenes and unlisted go-live tool refused")
            found = await call("stage_preview", {"scene_id": "be-right-back"})
            assert found == {"ok": True, "preview_scene_id": "be-right-back",
                             "program_scene_id": "camera", "program_unchanged": True}, found
            assert exe.with_suffix(".preview").read_text() == "be-right-back"
            print("PASS tools/call staged preview and preserved Program in CLI fixture")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="cueframe-stdio-") as folder:
        exe = Path(folder) / "isocast-fixture"
        exe.write_text(FIXTURE.replace("/usr/bin/env python3", sys.executable, 1))
        exe.chmod(0o700)
        asyncio.run(check(exe))
