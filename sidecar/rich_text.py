"""Rich-response sanitizer — the ONE gate untrusted AI-site HTML passes.

The AI chat site renders the model's answer as real DOM (headings, lists,
bold/italic, code, tables). The summarizer captures that rendered structure
verbatim (``summarizer.extractor.read_last_response_html``) so exports and the
in-app reader can replicate the formatting exactly — but the fragment is
UNTRUSTED site content: it must be whitelisted before it is stored, exported
or rendered anywhere.

This module re-serializes the fragment through :class:`html.parser.HTMLParser`
keeping only:

* structural/content tags — ``p, br, hr, h1-h6, ul, ol, li, strong, b, em, i,
  u, s, del, code, pre, blockquote, table, thead, tbody, tr, th, td, a, span,
  div, sup, sub, mark, figure, figcaption, details, summary``
* one attribute — ``a[href]``, and only with an ``http:``, ``https:`` or
  ``mailto:`` scheme (everything else drops the attribute, keeps the text)
* character data — re-escaped (entities are decoded by the parser, so the
  output carries no hidden markup)

Everything else is unwrapped (children kept, tag dropped) or, for the
dangerous set (``script, style, iframe, object, embed, svg, math, template,
noscript, form, head, title, link, meta, dialog, input, button, select,
textarea``), dropped WITH its content. Output is XHTML-compatible
(lowercase tags, ``<br />``-style voids, balanced tags, quoted attributes) so
EPUB chapters stay valid XML and WeasyPrint/WebView2 render it unchanged.

Two layout normalizations mirror browser recovery so the fragment always
reads like what the site showed:

* top-level inline content (text/inline tags directly under the fragment
  root) is wrapped into ``<p>`` elements — the wrapper is a REAL stack entry,
  so every close is emitted in true nesting order (no ``</p></b>`` inversions
  even for sloppy source markup);
* HTML-forbidden nesting auto-closes (``<p>one<p>two``, ``<h2>a<h3>b``),
  whitespace-only text between blocks never becomes empty paragraphs, and
  ``<pre>`` content keeps its spaces verbatim.

Pure stdlib, no package imports — safe to use from the summarizer, the
exporters and the HTTP layer without import cycles.
"""

from __future__ import annotations

import html
from html.parser import HTMLParser
from typing import Dict, List, Optional, Set, Tuple

__all__ = ["sanitize_rich_html"]

#: Tags kept verbatim (content preserved, attributes stripped).
_ALLOWED_TAGS = frozenset(
    {
        "p", "br", "hr",
        "h1", "h2", "h3", "h4", "h5", "h6",
        "ul", "ol", "li",
        "strong", "b", "em", "i", "u", "s", "del",
        "code", "pre", "blockquote",
        "table", "thead", "tbody", "tr", "th", "td",
        "a", "span", "div",
        "sup", "sub", "mark",
        "figure", "figcaption",
        "details", "summary",
    }
)

#: Inline tags — flow inside an open paragraph instead of closing it.
_INLINE_TAGS = frozenset(
    {
        "strong", "b", "em", "i", "u", "s", "del",
        "code", "a", "span", "sup", "sub", "mark", "br",
    }
)

_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})

#: Tags whose ENTIRE content is dropped (never re-serialized).
_DROP_WITH_CONTENT = frozenset(
    {
        "script", "style", "iframe", "object", "embed", "svg", "math",
        "template", "noscript", "form", "head", "title", "link", "meta",
        "dialog", "input", "button", "select", "textarea", "canvas",
        "audio", "video", "picture", "map", "base",
    }
)

#: Void elements — always self-closed, never pushed on the tag stack.
_VOID_TAGS = frozenset({"br", "hr"})

#: Auto-close rules: when ``tag`` starts while one of the listed tags is
#: still open directly above it on the stack, that open tag is closed first
#: (the same recovery browsers do — ``<p>one<p>two``, ``<h2>a<h3>b``, a new
#: ``<tr>`` after an unclosed ``<td>``). Source from a rendered DOM is
#: balanced anyway; this only normalizes pathological fragments.
_AUTOCLOSE: Dict[str, Set[str]] = {
    "p": {"p"} | _HEADINGS,
    "h1": _HEADINGS | {"p"},
    "h2": _HEADINGS | {"p"},
    "h3": _HEADINGS | {"p"},
    "h4": _HEADINGS | {"p"},
    "h5": _HEADINGS | {"p"},
    "h6": _HEADINGS | {"p"},
    "li": {"li", "p"},
    "td": {"td", "th"},
    "th": {"td", "th"},
    "tr": {"td", "th", "tr"},
    "hr": {"p", "li", "td", "th"},
    "ul": {"p"},
    "ol": {"p"},
    "table": {"p"},
    "pre": {"p"},
    "blockquote": {"p"},
    "div": {"p"},
    "details": {"p"},
    "figure": {"p"},
    "figcaption": {"p"},
    "summary": {"p"},
}
for _tag in ("thead", "tbody"):
    _AUTOCLOSE[_tag] = {"td", "th", "tr", "p"}

#: Only these URL schemes survive in ``<a href>``.
_SAFE_URL_SCHEMES = ("http:", "https:", "mailto:")

#: Defensive output cap — a runaway fragment must not balloon the database.
MAX_HTML_CHARS = 200_000


def _safe_href(value: Optional[str]) -> Optional[str]:
    """The href attribute value when its scheme is safe, else None."""
    if not value:
        return None
    candidate = value.strip()
    if candidate.lower().startswith(_SAFE_URL_SCHEMES):
        return candidate
    return None


class _Sanitizer(HTMLParser):
    """Streaming whitelist re-serializer (fragment in, XHTML fragment out)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: List[str] = []
        # Open allowed tags (tag, needs_close) in true nesting order — every
        # close is emitted by popping from here, so output is always balanced.
        self.stack: List[Tuple[str, bool]] = []
        # Depth counter for dropped containers (content suppressed entirely).
        self.drop_depth = 0
        # ``<pre>`` depth — inside pre, whitespace-only text is kept verbatim.
        self.pre_depth = 0
        # Stack index of the synthetic top-level <p> wrapper (None when no
        # wrapper is open). The wrapper is a real stack entry at the ROOT, so
        # any pop that reaches it also clears this.
        self.wrapper_index: Optional[int] = None
        # True when the open wrapper already received visible content (a
        # whitespace-only node between two inline tags stays a single space;
        # leading whitespace is dropped).

    # -- stack primitives -----------------------------------------------------

    def _pop_one(self) -> str:
        tag, needs_close = self.stack.pop()
        if needs_close:
            self.out.append(f"</{tag}>")
        if self.wrapper_index is not None and len(self.stack) <= (self.wrapper_index or 0):
            self.wrapper_index = None
        return tag

    def _pop_to(self, tag: str) -> None:
        """Pop-and-close down to the nearest open ``tag`` (inclusive)."""
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                while len(self.stack) > index:
                    self._pop_one()
                return

    def _auto_close(self, tag: str) -> None:
        """Close open tags the incoming block may not nest under."""
        closable = _AUTOCLOSE.get(tag)
        if not closable:
            return
        while self.stack and self.stack[-1][0] in closable:
            self._pop_one()

    # -- paragraph wrapper ----------------------------------------------------

    def _ensure_paragraph(self) -> None:
        """Open the synthetic top-level <p> (only exists at fragment root)."""
        if self.wrapper_index is not None or self.stack:
            return
        self.out.append("<p>")
        self.wrapper_index = len(self.stack)
        self.stack.append(("p", True))

    def _close_paragraph(self) -> None:
        """Close the synthetic wrapper (and any unclosed inline tags in it)."""
        if self.wrapper_index is None:
            return
        while len(self.stack) > self.wrapper_index:
            self._pop_one()
        self._pop_one()  # the wrapper itself

    # -- HTMLParser callbacks ------------------------------------------------

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001 — stdlib shape
        tag = tag.lower()
        if self.drop_depth:
            if tag in _DROP_WITH_CONTENT:
                self.drop_depth += 1
            return
        if tag in _DROP_WITH_CONTENT:
            self.drop_depth += 1
            self._close_paragraph()
            return
        if tag == "br":
            self._ensure_paragraph()
            self.out.append("<br />")
            return
        if tag == "hr":
            self._auto_close("hr")
            self.out.append("<hr />")
            return
        if tag == "pre":
            self._auto_close("pre")
            self.out.append("<pre>")
            self.stack.append(("pre", True))
            self.pre_depth += 1
            return
        if tag in _ALLOWED_TAGS:
            self._emit_start(tag, attrs)
            return
        # Unknown-but-harmless tag: children pass through, the tag is dropped.

    def handle_startendtag(self, tag: str, attrs) -> None:  # noqa: ANN001
        tag = tag.lower()
        if self.drop_depth or tag in _DROP_WITH_CONTENT:
            return  # empty dangerous element: nothing to drop
        if tag == "br":
            self._ensure_paragraph()
            self.out.append("<br />")
            return
        if tag == "hr":
            self._auto_close("hr")
            self.out.append("<hr />")
            return
        if tag in _ALLOWED_TAGS:
            # Empty allowed element: emit open+close (keeps XML balanced).
            if tag == "pre":
                self._auto_close("pre")
                self.out.append("<pre></pre>")
                return
            self._emit_start(tag, attrs)
            self._pop_one()

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self.drop_depth:
            if tag in _DROP_WITH_CONTENT:
                self.drop_depth -= 1
            return
        if tag in _DROP_WITH_CONTENT or tag not in _ALLOWED_TAGS:
            return  # unknown/dropped closer: children already passed through
        if tag in _VOID_TAGS:
            return  # stray </br>: ignore
        self._pop_to(tag)
        if tag == "pre":
            self.pre_depth = max(0, self.pre_depth - 1)

    def handle_data(self, data: str) -> None:
        if self.drop_depth or not data:
            return
        if data.strip():
            self._ensure_paragraph()
            self.out.append(html.escape(data, quote=False))
            return
        # Whitespace-only node: keep verbatim inside <pre>; inside an open
        # inline-flow container (p, heading, list/table cell, ...) that
        # already has content it collapses to one space (words separated
        # across inline tags must not merge); anywhere else it is layout
        # noise between blocks and is dropped.
        if self.pre_depth:
            self.out.append(data)
        elif self._inline_flow() and self._flow_has_content():
            self.out.append(" ")

    # -- paragraph inspection ---------------------------------------------------

    #: Containers whose DIRECT inline flow renders spaces between words.
    #: Whitespace-only text under one of these (possibly beneath inline tags)
    #: collapses to one space instead of being dropped as inter-block noise.
    #: Headings and list/table cells JOIN ``<p>`` here — the chat site
    #: renders '<h4><b>Chapter</b> <b>3</b></h4>' with the space as its own
    #: text node, and dropping it glued words together ("Chapter3").
    _INLINE_FLOW_CONTAINERS = frozenset(
        {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "td", "th",
         "blockquote", "figcaption", "summary"}
    )

    #: Block-level containers: whitespace right after their CLOSING tag is
    #: inter-block layout noise (e.g. the gap between ``</p>`` and ``<p>``
    #: inside a list item), never a word space.
    _BLOCK_TAGS = frozenset(
        {"p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "table",
         "thead", "tbody", "tr", "td", "th", "blockquote", "div", "pre",
         "figure", "figcaption", "details", "summary"}
    )

    def _inline_flow(self) -> bool:
        """True when whitespace now sits in an element's inline text flow.

        Walks the stack past inline tags (strong/em/span/...): the nearest
        flow container decides. A whitespace node between ``</p>`` and
        ``<p>`` inside a list item still fails the content check below, so
        inter-block noise stays dropped.
        """
        for tag, _needs_close in reversed(self.stack):
            if tag in _INLINE_TAGS:
                continue
            return tag in self._INLINE_FLOW_CONTAINERS
        return False

    def _flow_has_content(self) -> bool:
        """True when visible INLINE content precedes the current position.

        The last emitted chunk being an OPENING tag (``<p>``, ``<strong>``)
        means nothing rendered yet — leading whitespace stays dropped; the
        CLOSING tag of a BLOCK element means the gap is between blocks, not
        words; text or the closing tag of an inline element means a space
        between content must survive.
        """
        if not self.out:
            return False
        last = self.out[-1]
        if last.startswith("</") and last.endswith(">"):
            return last[2:-1] not in self._BLOCK_TAGS
        return not (last.startswith("<") and last.endswith(">"))

    # -- helpers ---------------------------------------------------------------

    def _emit_start(self, tag: str, attrs) -> None:  # noqa: ANN001
        if tag not in _INLINE_TAGS:
            self._auto_close(tag)
        if tag == "a":
            href = _safe_href(dict(attrs).get("href"))
            if href:
                self.out.append(f'<a href="{html.escape(href, quote=True)}">')
            else:
                # Unsafe/missing href: keep the anchor as plain inline text.
                self.out.append("<a>")
            self.stack.append((tag, True))
            return
        self.out.append(f"<{tag}>")
        self.stack.append((tag, True))

    def finish(self) -> str:
        """Close whatever is still open (unclosed tags, dangling wrapper)."""
        while self.stack:
            self._pop_one()
        return "".join(self.out)


def sanitize_rich_html(raw_html: Optional[str]) -> str:
    """Whitelist-re-serialize an untrusted rich-text fragment (XHTML out).

    Empty/whitespace input yields "". Malformed markup never raises — the
    parser recovers, unclosed tags are closed, junk is dropped. The result is
    safe to embed in EPUB XHTML, the PDF HTML document and
    ``dangerouslySetInnerHTML`` (no attributes beyond ``a[href]`` with a safe
    scheme, no event handlers, no dangerous containers).
    """
    if not raw_html or not raw_html.strip():
        return ""
    sanitizer = _Sanitizer()
    try:
        sanitizer.feed(raw_html)
        sanitizer.close()
        output = sanitizer.finish()
    except Exception:
        return ""  # unparseable fragment: degrade to plain-text-only
    return output[:MAX_HTML_CHARS]
