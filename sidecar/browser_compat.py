"""Browser compatibility report, Attach mode, and Browser trace (Task 3)."""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

#: Verified Chromium/Edge flags for the AI browser profile to prevent
#: occluded-window backgrounding and timer throttling.
#: ``msEdgeSleepingTabs`` was removed because Sleeping Tabs is a core Edge
#: setting/policy (``SleepingTabsEnabled``), not a ``--disable-features`` flag.
AI_BROWSER_FLAGS: List[str] = [
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
    "--disable-background-timer-throttling",
    "--disable-features=CalculateNativeWinOcclusion",
    "--no-first-run",
    "--no-default-browser-check",
    "--disk-cache-size=104857600",
    "--media-cache-size=52428800",
    "--disable-gpu-shader-disk-cache",
    "--disable-crash-reporter",
]

#: Default AI-browser mode justified by compatibility measurements:
#: Launch mode matches Attach mode on visibilityState, rAF (~60 fps), and
#: setInterval drift (<15ms max) while avoiding orphan browser processes.
DEFAULT_AI_BROWSER_MODE = "launch"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def launch_ai_browser_attach(
    playwright: Any,
    exe_path: str,
    user_data_dir: Path,
    *,
    extra_args: Optional[List[str]] = None,
) -> tuple[Any, Any, Optional[subprocess.Popen]]:
    """Launch system browser as a normal process and connect via CDP (Attach mode).

    Uses a dedicated ``--user-data-dir`` and ``--remote-debugging-port`` on
    127.0.0.1 (current Chrome/Edge restricts remote debugging on the default
    profile).
    """
    port = _free_port()
    user_data_dir.mkdir(parents=True, exist_ok=True)
    args = [
        exe_path,
        f"--remote-debugging-port={port}",
        "--remote-debugging-address=127.0.0.1",
        f"--user-data-dir={user_data_dir}",
        *AI_BROWSER_FLAGS,
        *(extra_args or []),
        "about:blank",
    ]
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 15.0
    last_err: Optional[Exception] = None
    while time.monotonic() < deadline:
        try:
            browser = await playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            ctx = browser.contexts[0] if browser.contexts else await browser.new_context()
            return browser, ctx, proc
        except Exception as exc:
            last_err = exc
            await asyncio.sleep(0.25)
    proc.terminate()
    raise RuntimeError(f"Attach mode failed to connect over CDP on port {port}: {last_err}")


async def capture_browser_trace(
    page: Any,
    out_dir: Path,
    *,
    console_errors: Optional[List[str]] = None,
    network_failures: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Capture a per-job Browser trace on failure (Task 3.4)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    url = getattr(page, "url", "") or ""
    try:
        vis = await page.evaluate("() => document.visibilityState")
    except Exception:
        vis = "unknown"
    try:
        mutations = await page.evaluate(
            "() => (window.__ns_mutations || []).slice(-30)"
        )
    except Exception:
        mutations = []
    screenshot_path = out_dir / f"trace_{int(time.time())}.png"
    try:
        await page.screenshot(path=str(screenshot_path))
    except Exception:
        screenshot_path = None

    return {
        "url": url,
        "visibilityState": vis,
        "mutations": mutations if isinstance(mutations, list) else [],
        "console_errors": (console_errors or [])[-30:],
        "network_failures": (network_failures or [])[-30:],
        "screenshot_path": str(screenshot_path) if screenshot_path else None,
    }


async def ensure_page_foreground(page: Any) -> None:
    """Bring hidden/occluded page forward before polling completion (Task 3.5)."""
    try:
        hidden = await page.evaluate("() => document.hidden || document.visibilityState !== 'visible'")
        if hidden:
            await page.bring_to_front()
    except Exception:
        pass
