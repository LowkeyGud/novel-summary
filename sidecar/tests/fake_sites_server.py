"""Local HTTP fake sites for offline integration and CI tests.

Serves two deterministic sites on ``127.0.0.1:<ephemeral_port>``:

1. **Fake AI chat** (``/ai``): static HTML/JS chat page supporting input box,
   send button, chunked streaming, stop button, regenerate, copy, new chat,
   plus ``?mode=normal|quota_exceeded|login_wall|selector_break``.
2. **Fake novel site** (``/novel/test-novel``): paginated TOC (pages 1..3),
   chapter pages with story prose + ads/navigation clutter, and broken
   chapters (HTTP 404/500 and locked/empty stub < 40 chars).
"""

from __future__ import annotations

import json
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlencode, urlsplit

FAKE_SITES_DIR = Path(__file__).resolve().parent / "fake_sites"
FAKE_AI_CHAT_HTML = FAKE_SITES_DIR / "fake_ai_chat.html"

CHAPTER_BODIES: dict[int, tuple[str, str]] = {
    1: (
        "Chapter 1: Dawn at the Border Gate",
        (
            "The mist hung low over the stone bridge as Lin Feng adjusted his pack and "
            "checked the iron seal at his belt. Every merchant wagon waiting along the "
            "cobblestone road carried lanterns that flickered against the cold wind.\n\n"
            "When the gatekeeper finally lifted the heavy wooden bar, the caravan rolled "
            "forward into the valley. Somewhere ahead lay the archive tower where the "
            "missing ledger had last been seen three winters ago."
        ),
    ),
    2: (
        "Chapter 2: The Ferryman's Ledger",
        (
            "By midday the road narrowed beside a swollen river whose waters ran dark with "
            "mountain silt. The old ferryman leaned on his pole and studied each traveler "
            "before naming his price in silver or news.\n\n"
            "Lin Feng offered neither coin nor flattery; instead he placed the brass token "
            "on the timber rail, and the ferryman quietly untied the rope without another word."
        ),
    ),
    3: (
        "Chapter 3: Lanterns in the Archive",
        (
            "Rain began to fall as dusk settled over the magistrate's outer courtyard. Inside "
            "the archive hall, rows of cedar shelves stretched upward into the shadows, each "
            "tagged with faded ink labels from previous reigns.\n\n"
            "Turning the brittle pages near the north window, Lin Feng found three entries "
            "torn from the autumn register and a wax imprint matching the governor's crest."
        ),
    ),
    4: (
        "Chapter 4: The Midnight Courier",
        (
            "A rider arrived at the third watch, his cloak stiff with sleet and mud from the "
            "northern pass. Before dismounting, he handed a sealed bamboo tube to the sentry "
            "and asked immediately for the quartermaster.\n\n"
            "Within minutes the courtyard bell rang twice, summoning the garrison captains to "
            "prepare the eastern causeway before first light."
        ),
    ),
}


def _render_toc_page(page: int) -> str:
    pages = {
        1: [(1, "Chapter 1: Dawn at the Border Gate"), (2, "Chapter 2: The Ferryman's Ledger")],
        2: [(3, "Chapter 3: Lanterns in the Archive"), (4, "Chapter 4: The Midnight Courier")],
        3: [(5, "Chapter 5: Missing Chapter (404)"), (6, "Chapter 6: Locked Chapter")],
    }
    entries = pages.get(page, [])
    items_html = "\n".join(
        f'        <li><a href="/novel/test-novel/chapter-{idx}">{title}</a></li>'
        for idx, title in entries
    )
    prev_link = f'<a href="/novel/test-novel?page={page - 1}">Previous</a>' if page > 1 else ""
    next_link = f'<a href="/novel/test-novel?page={page + 1}">Next</a>' if page < 3 else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Chronicles of the Test Harness - Page {page}</title>
</head>
<body>
  <header>
    <h1>Chronicles of the Test Harness</h1>
    <p class="author">Test Author</p>
  </header>
  <div class="ad-banner">Advertisement: Read more at example.com</div>
  <nav class="pagination" id="indexListPage" data-page-size="2" data-total-page="3" data-total-chapters="6">
    {prev_link}
    <span>Page {page} of 3</span>
    {next_link}
  </nav>
  <section class="chapter-list-container">
    <ul class="chapter-list">
{items_html}
    </ul>
  </section>
</body>
</html>"""


def _render_chapter_page(chapter_index: int) -> str:
    title, body = CHAPTER_BODIES[chapter_index]
    paragraphs = "\n".join(f"      <p>{para}</p>" for para in body.split("\n\n"))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>{title}</title>
</head>
<body>
  <nav class="top-nav">
    <a href="/novel/test-novel">Table of Contents</a>
    <a href="/novel/test-novel/chapter-{max(1, chapter_index - 1)}">Previous Chapter</a>
    <a href="/novel/test-novel/chapter-{chapter_index + 1}">Next Chapter</a>
  </nav>
  <div class="ad-banner">Advertisement: Join our Discord at https://discord.example.com</div>
  <article>
    <h1>{title}</h1>
    <div id="chapter-content">
{paragraphs}
    </div>
    <p>Translator's Note: Thank you for reading this test chapter!</p>
  </article>
  <aside class="sidebar">Popular Novels Today</aside>
  <script>window.__adLoaded = true;</script>
</body>
</html>"""


class _FakeSiteHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002 - silence stderr noise
        return

    def _send_html(self, status: int, body: str) -> None:
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _send_json(self, status: int, payload: object) -> None:
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_HEAD(self) -> None:  # noqa: N802
        self.send_response(HTTPStatus.OK)
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parts = urlsplit(self.path)
        path = parts.path.rstrip("/") or "/"
        qs = parse_qs(parts.query)
        state = getattr(self.server, "fake_state", None)

        if path in ("/ai", "/new"):
            self._send_html(HTTPStatus.OK, FAKE_AI_CHAT_HTML.read_text(encoding="utf-8"))
            return

        if path == "/novel/test-novel":
            page = int(qs.get("page", ["1"])[0])
            self._send_html(HTTPStatus.OK, _render_toc_page(page))
            return

        if path.startswith("/novel/test-novel/chapter-"):
            slug = path.rsplit("chapter-", 1)[-1]
            if slug == "5":
                status = int(qs.get("status", ["404"])[0])
                self._send_html(status, "<html><body><h1>Chapter not found</h1></body></html>")
                return
            if slug == "6":
                self._send_html(
                    HTTPStatus.OK,
                    "<html><body><div class='locked'>Locked chapter.</div></body></html>",
                )
                return
            if slug.isdigit() and int(slug) in CHAPTER_BODIES:
                self._send_html(HTTPStatus.OK, _render_chapter_page(int(slug)))
                return

        # --- Scraper v2 fake endpoints ---------------------------------------
        if path == "/custom-site/book-1":
            page = int(qs.get("page", ["1"])[0])
            if page == 1:
                self._send_html(
                    HTTPStatus.OK,
                    """<!DOCTYPE html><html><body>
                    <div class="custom-book-title">The Clockwork Spire</div>
                    <div class="custom-author">Ada Lovelace</div>
                    <div class="custom-toc">
                      <a class="chap-link" href="/custom-site/ch-1">Chapter 1: Gears</a>
                      <a class="chap-link" href="/custom-site/ch-2">Chapter 2: Brass</a>
                    </div>
                    <a class="custom-next" href="/custom-site/book-1?page=2">Next</a>
                    </body></html>""",
                )
            else:
                self._send_html(
                    HTTPStatus.OK,
                    """<!DOCTYPE html><html><body>
                    <div class="custom-toc">
                      <a class="chap-link" href="/custom-site/ch-3">Chapter 3: Steam</a>
                    </div>
                    </body></html>""",
                )
            return

        if path == "/custom-site/ch-1":
            part = int(qs.get("part", ["1"])[0])
            if part == 1:
                self._send_html(
                    HTTPStatus.OK,
                    """<!DOCTYPE html><html><body>
                    <h2 class="custom-chap-title">Chapter 1: Gears</h2>
                    <div class="custom-prose">
                      <p>The brass pendulum swung across the observatory with <em>steady</em> grace and <strong>iron</strong> weight.</p>
                      <span style="display:none">WATERMARK-HIDDEN-SPAM</span>
                      <div class="custom-junk">Promotional banner to strip</div>
                      <hr/>
                      <p>“Look at the dial,” whispered Mara as the gears clicked into alignment across the vaulted hall.</p>
                      <p>Read at spam-mirror.xyz for faster updates.</p>
                    </div>
                    <a class="custom-chap-next" href="/custom-site/ch-1?part=2">Next Page</a>
                    </body></html>""",
                )
            else:
                self._send_html(
                    HTTPStatus.OK,
                    """<!DOCTYPE html><html><body>
                    <div class="custom-prose">
                      <p>On the second landing, a bronze lantern lit the stone steps leading deeper beneath the spire.</p>
                      <p>She held her breath and stepped inside before the heavy shutter closed behind her.</p>
                    </div>
                    <a class="custom-chap-next" href="/custom-site/ch-2">Next Chapter</a>
                    </body></html>""",
                )
            return

        if path in ("/custom-site/ch-2", "/custom-site/ch-3"):
            num = path.rsplit("-", 1)[-1]
            self._send_html(
                HTTPStatus.OK,
                f"""<!DOCTYPE html><html><body>
                <h2 class="custom-chap-title">Chapter {num}: Continuation</h2>
                <div class="custom-prose">
                  <p>Chapter {num} unfolded across the quiet courtyard with dozens of lanterns swaying in the evening breeze while the watchman called the hour from the northern wall.</p>
                  <p>Every scholar inside the archive kept notes on the shifting constellations above the tower.</p>
                </div>
                </body></html>""",
            )
            return

        if path == "/novel/ajax-novel":
            self._send_html(
                HTTPStatus.OK,
                """<!DOCTYPE html><html><head><title>AJAX Chronicle</title></head><body>
                <h1>AJAX Chronicle</h1>
                <div id="toc-root" data-toc-url="/api/fake-toc/ajax-novel">Loading...</div>
                </body></html>""",
            )
            return

        if path == "/api/fake-toc/ajax-novel":
            self._send_json(
                HTTPStatus.OK,
                {
                    "chapters": [
                        {"title": "Chapter 1: Async Dawn", "url": "/novel/test-novel/chapter-1", "volume": "Vol 1"},
                        {"title": "Chapter 2: Async Dusk", "url": "/novel/test-novel/chapter-2", "volume": "Vol 1"},
                    ]
                },
            )
            return

        if path == "/novel/reversed-toc":
            self._send_html(
                HTTPStatus.OK,
                """<!DOCTYPE html><html><head><title>Reversed Serial</title></head><body>
                <ul class="chapter-list">
                  <li><a href="/novel/test-novel/chapter-4">Chapter 4: Fourth</a></li>
                  <li><a href="/novel/test-novel/chapter-3">Chapter 3: Third</a></li>
                  <li><a href="/novel/test-novel/chapter-2">Chapter 2: Second</a></li>
                  <li><a href="/novel/test-novel/chapter-1">Chapter 1: First</a></li>
                </ul>
                </body></html>""",
            )
            return

        if path == "/novel/complex-toc":
            self._send_html(
                HTTPStatus.OK,
                """<!DOCTYPE html><html><head><title>Volume & Split Serial</title></head><body>
                <div class="volume-block">
                  <h3>Volume 1: Origins</h3>
                  <ul>
                    <li><a href="/novel/complex-toc/chapter-1">Chapter 1: Start</a></li>
                    <li><a href="/novel/complex-toc/chapter-2-1">Chapter 2 (1): Split First</a></li>
                    <li><a href="/novel/complex-toc/chapter-2-2">Chapter 2 (2): Split Second</a></li>
                    <li><a href="/novel/complex-toc/chapter-4">Chapter 4: After Gap</a></li>
                  </ul>
                </div>
                <div class="volume-block">
                  <h3>Volume 2: Rise</h3>
                  <ul>
                    <li><a href="/novel/complex-toc/vol2-chapter-1">Chapter 1: New Arc</a></li>
                    <li><a href="/novel/complex-toc/vol2-chapter-2">Chapter 2: Ascent</a></li>
                  </ul>
                </div>
                </body></html>""",
            )
            return

        if path == "/novel/updatable-novel":
            count = state["updatable_count"] if state else 2
            rename_first = state["updatable_rename_first"] if state else False
            first_title = "Chapter 1: Revised Title" if rename_first else "Chapter 1: Original Title"
            items = [f'<li><a href="/novel/test-novel/chapter-1">{first_title}</a></li>']
            for i in range(2, count + 1):
                items.append(f'<li><a href="/novel/test-novel/chapter-{i}">Chapter {i}: Entry {i}</a></li>')
            self._send_html(
                HTTPStatus.OK,
                f"<html><head><title>Updatable Novel</title></head><body><ul>{''.join(items)}</ul></body></html>",
            )
            return

        if path == "/novel/quality-novel":
            self._send_html(
                HTTPStatus.OK,
                """<!DOCTYPE html><html><head><title>Quality Novel</title></head><body><ul>
                  <li><a href="/novel/quality-novel/chapter-1">Chapter 1: Normal</a></li>
                  <li><a href="/novel/quality-novel/chapter-2">Chapter 2: Short</a></li>
                  <li><a href="/novel/quality-novel/chapter-3">Chapter 3: Duplicate</a></li>
                  <li><a href="/novel/quality-novel/chapter-4">Chapter 4: Teaser</a></li>
                </ul></body></html>""",
            )
            return

        if path.startswith("/novel/quality-novel/chapter-"):
            slug = path.rsplit("chapter-", 1)[-1]
            long_prose = " ".join(["The caravan crossed the wind-swept stone bridge beneath flickering lanterns while the magistrate checked the iron seal."] * 12)
            if slug in ("1", "3"):
                self._send_html(
                    HTTPStatus.OK,
                    f"<html><body><article><h1>Chapter {slug}</h1><p>{long_prose}</p></article></body></html>",
                )
                return
            if slug == "2":
                self._send_html(
                    HTTPStatus.OK,
                    "<html><body><article><h1>Chapter 2</h1><p>This chapter is only a few words long, just enough to pass forty characters.</p></article></body></html>",
                )
                return
            if slug == "4":
                self._send_html(
                    HTTPStatus.OK,
                    "<html><body><article><h1>Chapter 4</h1><p>The warrior drew his blade at the gate. Preview ends here. Subscribe to unlock with coins on our premium tier.</p></article></body></html>",
                )
                return

        if path == "/novel/flaky-novel/chapter-1":
            if state is not None:
                state["flaky_calls"] += 1
                if state["flaky_calls"] <= 2:
                    self._send_html(HTTPStatus.SERVICE_UNAVAILABLE, "<html><body>Busy</body></html>")
                    return
            self._send_html(
                HTTPStatus.OK,
                "<html><body><article><h1>Flaky Chapter</h1><p>" + ("Recovered story prose after transient server error. " * 10) + "</p></article></body></html>",
            )
            return

        if path == "/novel/challenge-novel/chapter-1":
            if state is not None and not state["challenge_solved"]:
                self._send_html(
                    HTTPStatus.OK,
                    "<html><head><title>Just a moment...</title></head><body><div class='cf-turnstile'>Checking your browser</div></body></html>",
                )
                return
            self._send_html(
                HTTPStatus.OK,
                "<html><body><article><h1>Unblocked</h1><p>" + ("Story resumed cleanly after manual challenge solve. " * 10) + "</p></article></body></html>",
            )
            return

        self._send_html(HTTPStatus.NOT_FOUND, "<html><body>Not Found</body></html>")


class FakeSitesServer:
    """Thread-backed local HTTP server hosting fake AI chat + fake novel sites."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self._server = ThreadingHTTPServer((host, port), _FakeSiteHandler)
        self.state: dict = {
            "updatable_count": 2,
            "updatable_rename_first": False,
            "flaky_calls": 0,
            "challenge_solved": False,
        }
        self._server.fake_state = self.state  # type: ignore[attr-defined]
        self.host = host
        self.port = int(self._server.server_address[1])
        self._thread: Optional[threading.Thread] = None

    def set_updatable_chapters(self, count: int, *, rename_first: bool = False) -> None:
        self.state["updatable_count"] = count
        self.state["updatable_rename_first"] = rename_first

    def reset_state(self) -> None:
        self.state.update(
            {
                "updatable_count": 2,
                "updatable_rename_first": False,
                "flaky_calls": 0,
                "challenge_solved": False,
            }
        )

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def ai_url(self, mode: str = "normal", **params: str | int) -> str:
        query = {"mode": mode, **{k: str(v) for k, v in params.items()}}
        return f"{self.base_url}/ai?{urlencode(query)}"

    def novel_url(self, page: int = 1) -> str:
        if page == 1:
            return f"{self.base_url}/novel/test-novel"
        return f"{self.base_url}/novel/test-novel?page={page}"

    def chapter_url(self, chapter_index: int) -> str:
        return f"{self.base_url}/novel/test-novel/chapter-{chapter_index}"

    def start(self) -> "FakeSitesServer":
        if self._thread is None:
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def __enter__(self) -> "FakeSitesServer":
        return self.start()

    def __exit__(self, *_exc) -> None:
        self.stop()
