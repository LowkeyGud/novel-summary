"""Dev helper: run the sidecar from source against a TEST data dir and write
its handshake (port/token) to .test-data/handshake.json for browser testing.

Keeps running until killed; logs go to .test-data/sidecar.log (stdout is the
handshake line only, everything else is stderr).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DATA_DIR = REPO / ".test-data"
DATA_DIR.mkdir(exist_ok=True)

env = {
    **os.environ,
    "NOVEL_SUMMARY_DATA_DIR": str(DATA_DIR),
    "NOVEL_SUMMARY_PARENT_PID": str(os.getpid()),
}

proc = subprocess.Popen(
    [sys.executable, str(REPO / "sidecar" / "main.py")],
    stdout=subprocess.PIPE,
    stderr=open(DATA_DIR / "sidecar.log", "w", encoding="utf-8"),
    text=True,
    env=env,
    cwd=str(REPO),
)

handshake = proc.stdout.readline().strip()
prefix = "NOVEL_SUMMARY_HANDSHAKE "
if not handshake.startswith(prefix):
    print(f"no handshake: {handshake!r}", file=sys.stderr)
    sys.exit(1)

payload = json.loads(handshake[len(prefix):])
(DATA_DIR / "handshake.json").write_text(json.dumps(payload), encoding="utf-8")
print(f"sidecar on port {payload['port']} (token written to .test-data/handshake.json)")
proc.wait()
