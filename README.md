# Cueframe MCP Control

A source-only preview for running a few local Isocast studio controls from Codex or another MCP client. It does not include Cueframe, Isocast, or any installer.

- Read local studio status and scene IDs.
- Check whether Isocast detects a microphone. This does not capture audio or measure its signal.
- Stage a scene in Preview without sending a Take or changing Program. The companion checks Program before and after; these checks are not atomic against actions by another operator.
- Optionally request a five-second silent test pattern using the isolated recorder in an existing **Cueframe v0.2 Windows** package. The package is **not distributed here**. Omit the Windows recorder arguments when you do not already have it.

There is no **Go Live**, on-air Take, stream setup, arbitrary command execution, or media export. MCP runs over standard input/output; its server does not listen on the network. When enabled, the optional Windows test uses Cueframe's existing private loopback listener only during a test. A selected scene may show its existing sources in the local Preview, so test with a dummy scene first.

## Set up a local client

The four basic tools need a local [Isocast](https://github.com/anomalyco/isocast) with its command line executable; they don't require Cueframe. The expected command contract is from Isocast v0.0.11. Install Python 3.12+ and this project's dependency in a virtual environment:

    python -m venv .venv
    # Windows
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    # Linux/macOS
    .venv/bin/python -m pip install -r requirements.txt

Use the same virtual environment's Python to start the companion.

Sample Codex configuration (replace both absolute paths):

    [mcp_servers.cueframe]
    command = "C:/apps/cueframe-mcp/.venv/Scripts/python.exe"
    args = ["C:/apps/cueframe-mcp/cueframe_control.py", "--isocast", "C:/apps/Isocast/isocast.exe"]
    tool_timeout_sec = 75

Launch the native studio and choose a dummy collection with two scenes. Restart Codex, check /mcp, then ask it to read health and list scenes before explicitly asking to stage a preview. Verify in the studio that Program stays the same. For the optional Windows private pattern recorder only, append "--cueframe", "C:/apps/Cueframe/cueframe.exe", "--recordings", "C:/apps/Cueframe-MCP-Test" to args, point --isocast to the matching executable bundled in that Cueframe installation, and set tool_timeout_sec to 210. The recordings directory must already exist. Request a silent test clip and play the resulting MP4 locally.

## Tests and limitations

- python check_transport.py runs the actual stdio companion with the official Python MCP client and a disposable Isocast CLI fixture (Linux/macOS).
- python check_private_clip.py checks the private recorder request/reply contract with a disposable loopback fixture (Linux/macOS). That fixture does **not** create playable footage.
- Native Windows operation, real video capture/playback, audio signals, and a Codex model session were **not verified** for this companion. The fixture checks do not constitute a performance benchmark.

See THIRD-PARTY.md for the protocol references and dependency notices.
