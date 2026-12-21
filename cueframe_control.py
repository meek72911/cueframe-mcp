"""Opt-in, stdio-only Cueframe v0.2 companion. Run as a script, not a web server."""
import argparse
import asyncio
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

MAX = 2 * 1024 * 1024
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,255}\Z")
READY = re.compile(rb"http://127\.0\.0\.1:[1-9][0-9]{0,4}/[0-9a-f]{40}/\r?\n\Z")
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False, idempotentHint=False)


class Rejected(Exception):
    """Only fixed, public text is allowed in an instance."""


def decode(raw):
    if len(raw) > MAX:
        raise Rejected("Local recorder reply exceeded the limit.")
    try:
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise Rejected("Local recorder returned an unexpected reply.") from exc


def clean_env():
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("ISOCAST_")}


def scene_id(value):
    return value if isinstance(value, str) and ID.fullmatch(value) else None


class Control:
    def __init__(self, engine, cueframe=None, recordings=None, *, windows=None):
        self.engine = engine
        self.cueframe = cueframe
        self.recordings = recordings
        self.windows = os.name == "nt" if windows is None else windows
        self.serial = threading.Lock()
        self.attempts = 0

    def cli(self, *args):
        # Absolute, operator-selected executable; never shell, user URL, or environment override.
        try:
            with tempfile.TemporaryFile() as out:
                p = subprocess.run(
                    [str(self.engine), "--engine", "local", *args, "--json"],
                    stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL,
                    env=clean_env(), timeout=12, check=False,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                if p.returncode:
                    raise Rejected("Isocast did not complete the local action.")
                out.seek(0)
                return decode(out.read(MAX + 1))
        except (OSError, subprocess.SubprocessError) as exc:
            raise Rejected("Cannot reach the configured local Isocast CLI.") from exc

    def health(self):
        r = self.cli("status")
        if r.get("state") not in ("idle", "starting", "recording"):
            raise Rejected("Could not verify the local engine state.")
        return {
            "engine_running": isinstance(r.get("daemon"), dict),
            "recording_state": r["state"], "finalizing": r.get("finalizing") is True,
            "program_scene_id": scene_id(r.get("scene")),
            "preview_scene_id": scene_id(r.get("preview")),
        }

    def active_studio(self):
        if not self.health()["engine_running"]:
            raise Rejected("Open the native Isocast studio before using scene tools.")

    def scenes(self):
        self.active_studio()
        return self._scene_list()

    def _scene_list(self):
        r = self.cli("get")
        setup = r.get("setup")
        rows = setup.get("scenes") if isinstance(setup, dict) else None
        if not isinstance(rows, list):
            raise Rejected("No readable native scene collection is loaded.")
        ids = [row.get("id") for row in rows if isinstance(row, dict)]
        return {"scene_ids": [v for v in ids[:250] if scene_id(v)], "truncated": len(ids) > 250}

    def microphones(self):
        rows = self.cli("devices").get("microphones")
        if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
            raise Rejected("Could not verify the OS microphone inventory.")
        return {"device_count": len(rows), "default_detected": any(x.get("default") is True for x in rows),
                "signal_measured": False}

    def preview(self, selected):
        if not scene_id(selected):
            raise Rejected("Use a valid ID from list_native_scenes.")
        before = self.health()
        if not before["engine_running"]:
            raise Rejected("Open the native Isocast studio before staging a preview.")
        if before["program_scene_id"] is None:
            raise Rejected("Could not verify the native Program scene.")
        if selected not in self._scene_list()["scene_ids"]:
            raise Rejected("The scene is no longer available. List scenes again.")
        response = self.cli("preview", selected, "--canvas", "main")
        after = self.health()
        if (not after["engine_running"] or response.get("canvas", "main") != "main"
                or response.get("preview") != selected
                or after["preview_scene_id"] != selected
                or before["program_scene_id"] != after["program_scene_id"]
                or response.get("scene") != before["program_scene_id"]):
            raise Rejected("Could not verify preview and unchanged Program. Check the native studio before retrying.")
        return {"preview_scene_id": selected, "program_scene_id": after["program_scene_id"],
                "program_unchanged": True}

    def clip(self):
        if not (self.windows and self.cueframe and self.recordings):
            raise Rejected("The optional Windows private recorder is not configured.")
        if self.attempts >= 3:
            raise Rejected("Three clip attempts used. Restart the MCP companion if you need another.")
        self.attempts += 1
        try:
            # Each run gets a fresh private folder. Existing recordings are never overwritten.
            folder = Path(tempfile.mkdtemp(prefix="MCP-Test-", dir=self.recordings))
            with tempfile.TemporaryDirectory(prefix="cueframe-startup-") as temp:
                startup = Path(temp) / "boot.txt"
                with startup.open("xb", buffering=0) as boot:
                    child = subprocess.Popen(
                        [str(self.cueframe), "isocast", str(self.engine), str(folder), "--headless"],
                        stdin=subprocess.DEVNULL, stdout=boot, stderr=subprocess.DEVNULL, env=clean_env(),
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                    )
                try:
                    base = self._wait_ready(child, startup)
                    data = self._pattern_check(base)
                finally:
                    if child.poll() is None:
                        child.terminate()
                        try:
                            child.wait(timeout=8)
                        except subprocess.TimeoutExpired:
                            child.kill()
                            child.wait(timeout=5)
        except (OSError, ValueError, http.client.HTTPException, subprocess.SubprocessError) as exc:
            raise Rejected("The private Windows check did not finish. Review the configured recordings folder.") from exc
        report = data.get("files")
        if data.get("ok") is not True or not isinstance(report, list) or len(report) != 1:
            raise Rejected("Native recording checks did not pass. Inspect the local take before retrying.")
        try:
            output = Path(report[0]["path"]).resolve(strict=True)
            frames = report[0]["frames"]
            duration = data["duration_seconds"]
            if (not output.is_relative_to(folder.resolve()) or output.suffix.lower() != ".mp4"
                    or not output.is_file() or output.stat().st_size == 0
                    or type(frames) is not int or frames <= 0
                    or type(report[0]["audio_tracks"]) is not int or report[0]["audio_tracks"] != 0
                    or type(duration) not in (float, int) or not 4.5 <= duration <= 8):
                raise ValueError
        except (TypeError, KeyError, ValueError, OSError) as exc:
            raise Rejected("The private engine did not verify a finished MP4.") from exc
        return {"test_folder": folder.name, "duration_seconds": duration, "reported_frames": frames,
                "audio_recorded": False, "live_stream_started": False, "playback_verified": False}

    @staticmethod
    def _wait_ready(child, startup):
        end = time.monotonic() + 10
        while time.monotonic() < end and child.poll() is None:
            # Use a separate handle/offset: on Windows inherited stdout shares its file pointer.
            with startup.open("rb") as reader:
                raw = reader.readline(256)
            if READY.fullmatch(raw):
                return urlsplit(raw.decode("ascii").strip())
            if b"\n" in raw or len(raw) == 256:
                break
            time.sleep(.05)
        raise Rejected("Could not confirm the private Cueframe listener.")

    @staticmethod
    def _pattern_check(base):
        origin = f"http://{base.hostname}:{base.port}"
        conn = http.client.HTTPConnection("127.0.0.1", base.port, timeout=180)
        try:
            conn.request("POST", base.path + "native/check", body=json.dumps({
                "test_pattern": True, "height": 360, "duration_seconds": 5,
                "mic": False, "system_audio": False, "composite": False,
                "request_id": "mcp-test",
            }), headers={"Origin": origin, "X-Cueframe": "1", "Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status != 200:
                raise Rejected("Cueframe rejected the private pattern check.")
            return decode(response.read(MAX + 1))
        finally:
            conn.close()


def make_server(control):
    server = FastMCP("cueframe-local-control")

    async def invoke(func, *args):
        def run():
            if not control.serial.acquire(blocking=False):
                return {"ok": False, "error": "A local Cueframe action is already running."}
            try:
                return {"ok": True, **func(*args)}
            except Rejected as exc:
                return {"ok": False, "error": str(exc)}
            finally:
                control.serial.release()
        return await asyncio.to_thread(run)

    @server.tool(annotations=READ)
    async def get_studio_health() -> dict[str, object]:
        """Read local Isocast recording state and main Program/Preview scene IDs."""
        return await invoke(control.health)

    @server.tool(annotations=READ)
    async def list_native_scenes() -> dict[str, object]:
        """List only the IDs of scenes in the locally running native studio."""
        return await invoke(control.scenes)

    @server.tool(annotations=READ)
    async def check_microphone_presence() -> dict[str, object]:
        """Check whether Windows/Isocast lists a mic. Never opens a mic or measures sound."""
        return await invoke(control.microphones)

    @server.tool(annotations=WRITE)
    async def stage_preview(scene_id: str) -> dict[str, object]:
        """Stage a main-canvas preview; never cut/take to the on-air Program."""
        return await invoke(control.preview, scene_id)

    if control.windows and control.cueframe and control.recordings:
        @server.tool(annotations=WRITE)
        async def record_private_test_clip() -> dict[str, object]:
            """Record a five-second silent synthetic pattern, never screen, mic, or live stream."""
            return await invoke(control.clip)
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isocast", required=True, type=Path)
    parser.add_argument("--cueframe", type=Path)
    parser.add_argument("--recordings", type=Path)
    a = parser.parse_args()
    if bool(a.cueframe) != bool(a.recordings):
        parser.error("Use --cueframe and --recordings together, or omit both.")
    if a.cueframe and os.name != "nt":
        parser.error("The optional Cueframe private recording adapter requires Windows.")
    for exe, name in ((a.isocast, "isocast.exe"), (a.cueframe, "cueframe.exe")):
        if exe and not exe.resolve().is_file():
            parser.error("Select existing local application executables.")
        if exe and os.name == "nt" and (exe.resolve().name.lower() != name or str(exe.resolve()).startswith("\\\\")):
            parser.error("Select the local executables from the Windows ZIP.")
    if a.recordings and (not a.recordings.resolve().is_dir() or str(a.recordings.resolve()).startswith("\\\\")):
        parser.error("Create and select an existing local recordings folder.")
    control = Control(a.isocast.resolve(), a.cueframe.resolve() if a.cueframe else None,
                      a.recordings.resolve() if a.recordings else None)
    make_server(control).run(transport="stdio")


if __name__ == "__main__":
    main()
