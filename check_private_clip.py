"""Checks the Windows launcher contract on Linux with a fixture (not native proof)."""
import tempfile
from pathlib import Path

from cueframe_control import Control, Rejected

FIXTURE = '''#!/usr/bin/env python3
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
import json, sys, os
assert len(sys.argv) == 5 and sys.argv[1] == "isocast" and sys.argv[4] == "--headless"
assert "ISOCAST_ENGINE" not in os.environ
folder = Path(sys.argv[3])
nonce = "abcd" * 10
class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        assert self.path == f"/{nonce}/native/check"
        assert self.headers["Origin"] == f"http://127.0.0.1:{server.server_port}"
        assert self.headers["X-Cueframe"] == "1"
        assert json.loads(self.rfile.read(int(self.headers["Content-Length"]))) == {
            "test_pattern": True, "height": 360, "duration_seconds": 5, "mic": False,
            "system_audio": False, "composite": False, "request_id": "mcp-test"}
        clip = folder / "pattern.mp4"
        clip.write_bytes(b"test fixture only, not playable")
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"ok":True, "duration_seconds":5,
                                    "files":[{"path":str(clip), "frames":150, "audio_tracks":0}]}).encode())
server = HTTPServer(("127.0.0.1", 0), Handler)
print(f"http://127.0.0.1:{server.server_port}/{nonce}/", flush=True)
server.serve_forever()
'''

with tempfile.TemporaryDirectory(prefix="cueframe-recorder-check-") as folder:
    source = Path(folder)
    exe = source / "cueframe-fixture"
    exe.write_text(FIXTURE)
    exe.chmod(0o700)
    subject = Control(exe, exe, source, windows=True)
    consumed = set()
    for _ in range(3):
        result = subject.clip()
        name = result["test_folder"]
        assert name not in consumed
        consumed.add(name)
        assert result["duration_seconds"] == 5 and result["reported_frames"] == 150
        assert not result["live_stream_started"] and not result["audio_recorded"]
        assert not result["playback_verified"] and str(source) not in str(result)
    try:
        subject.clip()
    except Rejected as exc:
        assert "Three clip attempts" in str(exc)
    else:
        raise AssertionError("Expected clip rate cap")
    print("PASS isolated launcher contract, fixed silent test profile, fresh output folders, redacted paths and three-attempt cap (fixture only)")
