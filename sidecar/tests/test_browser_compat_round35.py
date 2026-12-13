"""Round 3.5 browser compatibility, trace, and self-check tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "sidecar"))

from browser_compat import AI_BROWSER_FLAGS, DEFAULT_AI_BROWSER_MODE, capture_browser_trace
from routers.selfcheck import _check_browser


def test_ai_browser_flags_verified() -> None:
    joined = " ".join(AI_BROWSER_FLAGS)
    assert "msEdgeSleepingTabs" not in joined
    assert "--disable-features=CalculateNativeWinOcclusion" in AI_BROWSER_FLAGS
    assert "--disable-backgrounding-occluded-windows" in AI_BROWSER_FLAGS
    assert DEFAULT_AI_BROWSER_MODE == "launch"


@pytest.mark.asyncio
async def test_capture_browser_trace_on_forced_failure(tmp_path: Path) -> None:
    class FakePage:
        url = "http://127.0.0.1:9999/fake_ai_chat.html?mode=error"

        async def evaluate(self, script: str):
            if "visibilityState" in script:
                return "visible"
            if "__ns_mutations" in script:
                return [{"type": "childList", "target": "#messages"}]
            return None

        async def screenshot(self, path: str) -> None:
            Path(path).write_bytes(b"\x89PNG\r\n\x1a\n")

    trace = await capture_browser_trace(
        FakePage(),
        tmp_path,
        console_errors=["TypeError: forced error"],
        network_failures=["500 /api/chat"],
    )
    assert trace["url"].endswith("mode=error")
    assert trace["visibilityState"] == "visible"
    assert len(trace["mutations"]) == 1
    assert trace["console_errors"] == ["TypeError: forced error"]
    assert trace["network_failures"] == ["500 /api/chat"]
    assert trace["screenshot_path"] is not None
    assert Path(trace["screenshot_path"]).is_file()


def test_selfcheck_reports_active_browser_and_mode() -> None:
    item = _check_browser()
    assert item.id == "browser"
    assert item.status in ("ok", "warn")
    assert "mode" in item.detail.lower()
