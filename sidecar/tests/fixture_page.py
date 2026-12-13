"""Fixture-backed Playwright page mock for the summarizer E2E test.

:class:`ChatSiteRunner` spawns ``tests/js_chat_site.cjs`` (node + jsdom — a
dev dependency of the frontend test harness, resolved via NODE_PATH) and
speaks one JSON object per line over stdio. The node side holds a REAL jsdom
document built from the recorded chat-page fixtures in
``tests/fixtures/chat_page/`` and simulates the chat site: every prompt gets
a streamed answer, the stop button appears while streaming and disappears
when the answer finishes, and every mutation stamps
``window.__nsLastMutation`` — exactly the state the REAL extractor JS
(MutationObserver installer + quiet-window predicate + last-container
reader, all run VERBATIM inside jsdom) consumes.

:class:`FixtureChatPage` implements the narrow Playwright page surface the
summarizer touches (``goto``/``content``/``locator().count()/is_visible()/
fill/click/press``/``evaluate``/``wait_for_function``/``close``) so the REAL
:class:`~summarizer.providers.generic_chat.GenericChatProvider` and
:func:`~summarizer.batcher.summarize_range` can drive it unchanged.

Ops are concurrent-safe: ids match responses on a dedicated reader thread,
so the extractor's primary/fallback race can have evaluate and wait ops in
flight at the same time (node serializes them at its await points, like a
real browser page would).

This is test-only infrastructure: nothing in ``sidecar/`` imports it.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

#: Where the recorded chat-page fixtures live.
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "chat_page"

#: Real-time ceiling for ONE node round trip. wait_for_function loops in
#: virtual time (bounded by its virtual timeout), so even the longest op
#: finishes in ~seconds of real time; 120 s is a diagnostic guard, not a
#: semantic timeout.
_OP_TIMEOUT_S = 120.0


class ChatSiteUnavailable(Exception):
    """node or the jsdom package is missing — the E2E tests skip."""


def chat_site_available() -> bool:
    """True when the node + jsdom runtime of the fixture site is usable."""
    if shutil.which("node") is None:
        return False
    return _frontend_node_modules() is not None


def _frontend_node_modules() -> Optional[Path]:
    """The frontend's node_modules (jsdom is its dev dependency)."""
    repo_root = Path(__file__).resolve().parents[2]
    candidate = repo_root / "frontend" / "node_modules"
    if (candidate / "jsdom" / "package.json").is_file():
        return candidate
    return None


def load_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


def load_responses() -> List[str]:
    payload = json.loads((FIXTURES_DIR / "responses.json").read_text(encoding="utf-8"))
    return list(payload["responses"])


class ChatSiteRunner:
    """One node subprocess = one recorded chat session (one browser page)."""

    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen] = None
        self._pending: Dict[int, "asyncio.Future"] = {}
        self._next_id = 1
        self._stderr_tail: List[str] = []
        self._ops: List[str] = []  # op names seen by THIS wrapper (arrival order)
        self._reader: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        if self._proc is not None:
            raise RuntimeError("chat site already started")
        script = Path(__file__).resolve().parent / "js_chat_site.cjs"
        node_modules = _frontend_node_modules()
        if shutil.which("node") is None or node_modules is None:
            raise ChatSiteUnavailable("node or frontend/node_modules/jsdom missing")
        env = os.environ.copy()
        env["NODE_PATH"] = str(node_modules)
        self._proc = subprocess.Popen(
            ["node", str(script)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self._loop = asyncio.get_running_loop()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    async def init(self, url: str) -> dict:
        """Load the recorded fixtures into the site and return its state."""
        return await self.request(
            "init",
            url=url,
            input_html=load_fixture("chat_page_input.html"),
            streaming_html=load_fixture("chat_page_streaming.html"),
            finished_html=load_fixture("chat_page_finished.html"),
            responses=load_responses(),
        )

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    # -- protocol ------------------------------------------------------------

    async def request(self, op: str, *, timeout_s: float = _OP_TIMEOUT_S, **payload: Any) -> dict:
        if self._proc is None or self._proc.stdin is None:
            raise RuntimeError("chat site not running")
        req_id = self._next_id
        self._next_id += 1
        self._ops.append(op)
        fut: asyncio.Future = self._loop.create_future()
        self._pending[req_id] = fut
        line = json.dumps({"id": req_id, "op": op, **payload})
        try:
            self._proc.stdin.write(line + "\n")
            self._proc.stdin.flush()
        except (BrokenPipeError, ValueError) as exc:
            self._pending.pop(req_id, None)
            raise RuntimeError(f"chat site pipe broke during {op}: {exc}") from exc
        try:
            msg = await asyncio.wait_for(fut, timeout=timeout_s)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            self._pending.pop(req_id, None)  # abandon — late response is dropped
            raise
        if not msg.get("ok"):
            raise RuntimeError(f"chat site op {op} failed: {msg.get('error')}")
        return msg

    def _read_loop(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        stderr_thread.start()
        for line in self._proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue  # never crash the reader on foreign output
            fut = self._pending.pop(msg.get("id"), None)
            if fut is None or fut.done():
                continue  # abandoned (timed out / cancelled) or boot noise
            self._loop.call_soon_threadsafe(self._settle, fut, msg)

    def _drain_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        for line in self._proc.stderr:
            self._stderr_tail.append(line.rstrip())
            del self._stderr_tail[:-20]  # keep a bounded tail for diagnostics

    @staticmethod
    def _settle(fut: "asyncio.Future", msg: dict) -> None:
        if not fut.done():
            fut.set_result(msg)

    # -- introspection -------------------------------------------------------

    async def snapshot(self) -> dict:
        """DOM/ops/waits snapshot for assertions."""
        return await self.request("snapshot")

    @property
    def ops(self) -> List[str]:
        return list(self._ops)

    @property
    def stderr_tail(self) -> List[str]:
        return list(self._stderr_tail)


class FixtureLocator:
    """Playwright Locator stand-in over the node site (count-based)."""

    def __init__(self, page: "FixtureChatPage", selector: str) -> None:
        self._page = page
        self.selector = selector

    @property
    def first(self) -> "FixtureLocator":
        return self

    async def count(self) -> int:
        msg = await self._page.runner.request("count", selector=self.selector)
        return int(msg["count"])

    async def is_visible(self) -> bool:
        msg = await self._page.runner.request("is_visible", selector=self.selector)
        return bool(msg["visible"])

    async def fill(self, text: str) -> None:
        await self._page.runner.request("fill", selector=self.selector, text=text)

    async def click(self, timeout: int = 0) -> None:
        await self._page.runner.request("click", selector=self.selector)

    async def press(self, key: str) -> None:
        await self._page.runner.request("press", key=key)


class FixtureChatPage:
    """The narrow Playwright page surface, backed by the jsdom chat site.

    Recording: ``send_count`` counts submitted prompts, ``goto_urls`` the
    navigations — the E2E assertions on "one chat, three prompts" read these.
    """

    def __init__(self, runner: ChatSiteRunner) -> None:
        self.runner = runner
        self.goto_urls: List[str] = []
        self.closed = False
        self.send_count = 0
        #: Entries appended by the node side for every wait_for_function:
        #: {resolved, polls, quiet_ms, last_mutation, final_now, ...}.
        self.wait_results: List[dict] = []

    # -- navigation / content --------------------------------------------------

    async def goto(self, url: str, timeout: int = 0, wait_until: str = "load") -> None:
        self.goto_urls.append(url)
        await self.runner.request("goto", url=url)

    async def content(self) -> str:
        msg = await self.runner.request("content")
        return str(msg["html"])

    async def close(self) -> None:
        self.closed = True
        try:
            await self.runner.request("close")
        except RuntimeError:
            pass  # site may already be gone

    # -- locator -----------------------------------------------------------------

    def locator(self, selector: str) -> FixtureLocator:
        return FixtureLocator(self, selector)

    # -- scripting ----------------------------------------------------------------

    async def evaluate(self, js: str, arg: Any = None) -> Any:
        msg = await self.runner.request("evaluate", js=js, arg=arg)
        return msg.get("result")

    async def wait_for_function(self, js: str, timeout: int = 0, polling: Any = None) -> Any:
        msg = await self.runner.request(
            "wait_for_function",
            js=js,
            timeout_ms=int(timeout),
            polling_ms=int(polling) if polling else 250,
        )
        self.wait_results.append({k: msg[k] for k in msg if k not in ("id", "ok")})
        return msg.get("resolved", True)

    # -- convenience for tests ---------------------------------------------------

    async def send_prompt(self, prompt: str, selector: str = "textarea") -> None:
        """fill + submit, the same two steps ``GenericChatProvider`` performs."""
        await self.fill(selector, prompt)
        await self.runner.request("click", selector="button[type='submit']")
        self.send_count += 1

    async def fill(self, selector: str, text: str) -> None:
        await self.runner.request("fill", selector=selector, text=text)
