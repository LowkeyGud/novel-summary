"""Response completion detection + text extraction (B2).

Two independent completion signals race; the first to fire wins, so a site
that breaks one signal still gets detected by the other. A fixed
``sleep(N)`` is NEVER a completion signal.

* **Primary — DOM mutation observer.** A MutationObserver installed once per
  page stamps ``window.__nsLastMutation`` on every DOM change. A
  ``wait_for_function`` predicate is satisfied when the last response
  container has non-empty text, the page has been quiet for
  ``DOM_QUIET_MS``, and the stop button (still-generating indicator) is
  gone.
* **Fallback — text-stability heuristic.** Poll every 500 ms; the response
  counts as complete when the extracted text is byte-identical for
  ``response_stability_polls`` (default 3) consecutive polls — never while
  a stop button is visible (``hold_gate``).

A winning signal is then CONFIRMED: after ``CONFIRM_QUIET_S`` the text is
re-read and accepted only when it stopped growing (fingerprint unchanged).
A stability/quiet window can also occur mid-stream (the site stalls between
chunks); without the confirmation pass a truncated response used to be
saved.

**Stall escape hatch (never gates forever on the site's stop indicator).**
A chat site can leave the "still generating" indicator visible after every
visible character has arrived — a dropped streaming connection, a hung
final event, or a long research/tool phase under heavy tab concurrency. The
old detector treated that as "still generating" forever and burned the
whole 180 s budget, even though the answer was complete on screen. The
stability wait now accepts a response whose content fingerprint has been
IDENTICAL for ``STALL_GRACE_S`` even while the stop indicator is up (plain
text stability, for a third of a minute, is not a stream — it is a stall).
The confirmation pass still rejects text that grows afterwards.

**Volatile-chrome-proof fingerprint.** Chat sites render blinking carets,
live "thinking for Ns" timers and action toolbars INSIDE the response
container, so its plain ``innerText`` is never byte-identical while such
chrome animates. Stability is therefore measured on a content-only copy of
the container (buttons/svg/timers/live regions/aria-hidden nodes removed,
zero-width characters and whitespace runs normalized); the SAVED text still
comes from the established plain-text reader.

If both signals fail within the overall timeout, ``ResponseTimeoutError``
raises and the chapter retries once per the batching contract. The error's
``details`` carry a classified cause (``no_response`` /
``text_never_stable`` / ``generating_indicator_never_cleared``) so the next
run explains itself.

The saved text is the response container's plain text, trimmed and
newline-normalized — VERBATIM otherwise (frozen contract: no markdown
post-processing in Phase 1).

Browser calls sit behind tiny interfaces (``page.evaluate`` /
``page.wait_for_function``) so unit tests drive everything with fakes.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, Awaitable, Callable, Optional, Sequence

from summarizer.errors import EmptyResponseError, ResponseTimeoutError
from summarizer.locators import css_only_alternatives, locate_first

#: Poll cadence of the fallback stability loop (B2 spec: every 500 ms).
POLL_INTERVAL_MS = 500

#: The page must be mutation-free this long before the observer signal
#: counts as "finished" (covers trailing re-renders, avatars, timestamps).
DOM_QUIET_MS = 1200

#: Poll cadence of the primary wait_for_function predicate.
PRIMARY_POLLING_MS = 250

#: After a completion signal fires, the text is re-read this many seconds
#: later and accepted only when it stopped growing AND no stop button is
#: up. A stability/quiet window can also occur MID-STREAM (the site stalls
#: between chunks), which used to save truncated responses.
CONFIRM_QUIET_S = 2.0

#: Maximum wait for one chapter response (B2 sketch default).
RESPONSE_TIMEOUT_MS = 180_000

#: How long the content fingerprint must stay IDENTICAL while the site still
#: shows its "generating" indicator before that indicator is treated as stale
#: (a dropped stream / hung final event). A real streaming answer changes its
#: text within seconds; 40 s of byte-identical content is a stall, not a
#: generation. Never a blind sleep: the text must already be complete-looking
#: and frozen for this whole window.
STALL_GRACE_S = 40.0

#: Zero-width / invisible characters that some chat UIs toggle inside the
#: response container (streaming caret, selection markers). They must never
#: make otherwise identical content look like it is still growing.
_INVISIBLE_CHARS = "\u200b\u200c\u200d\u200e\u200f\u2060\ufeff\u00ad"

Clock = Callable[[], float]
Sleeper = Callable[[float], Awaitable[None]]

# ---------------------------------------------------------------------------
# Pure helpers (unit-tested without any browser)
# ---------------------------------------------------------------------------


def clean_response_text(raw: str) -> str:
    """Normalize line endings and trim — content stays verbatim.

    (``innerText`` yields ``\r\n`` and trailing spaces before line breaks on
    some engines; that is transport noise, not content. The frozen contract
    forbids further rewriting.)
    """
    if raw is None:
        return ""
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)  # display noise at line ends
    return text.strip()


def normalize_fingerprint(raw: str) -> str:
    """Content fingerprint used for stability checks only (never saved).

    Drops zero-width/invisible characters and collapses whitespace runs, so
    a blinking caret, a selection marker or re-wrapped markup cannot make an
    otherwise finished answer look like it is still streaming.
    """
    if not raw:
        return ""
    text = raw.translate({ord(ch): None for ch in _INVISIBLE_CHARS})
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text).strip()


async def poll_until_stable(
    read_text: Optional[Callable[[], Awaitable[str]]] = None,
    *,
    read_state: Optional[Callable[[], Awaitable[tuple]]] = None,
    required_polls: int = 3,
    poll_interval_s: float = POLL_INTERVAL_MS / 1000,
    timeout_s: float = RESPONSE_TIMEOUT_MS / 1000,
    clock: Optional[Clock] = None,
    sleeper: Optional[Sleeper] = None,
    hold_gate: Optional[Callable[[], Awaitable[bool]]] = None,
    stall_grace_s: float = 0.0,
    stable_for_ms: int = 0,
    verdict: Optional[dict] = None,
) -> str:
    """Fallback signal: wait until the response fingerprint stops changing.

    Either ``read_text`` (plain text; the fingerprint equals the cleaned
    text) or ``read_state`` (returns ``(text, fingerprint)`` — the streaming
    reader, whose fingerprint ignores volatile chrome) feeds the loop. Empty
    readings never count toward stability. ``hold_gate`` (when given) reports
    "the site is still generating": while it is True nothing is accepted
    from stability alone — UNLESS ``stall_grace_s`` > 0 and the fingerprint
    has been identical for that many seconds (the site's indicator is stale:
    a dropped stream, not an active one). ``stable_for_ms`` additionally
    requires the fingerprint to remain unchanged for at least N milliseconds.

    ``verdict`` (optional dict) receives HOW the text was accepted:
    ``{"stable_elapsed_s": float, "via_grace": bool}`` — the confirmation
    pass needs it to tell a stall-grace accept (stale indicator, accept
    despite a still-up stop control) from a short stability win (possible
    reasoning/"thinking" pause — keep waiting while the stop control is up).
    Raises :class:`ResponseTimeoutError` when stability is not reached within
    ``timeout_s``.
    """
    clock = clock or time.monotonic

    async def _sleep(seconds: float) -> None:
        await asyncio.sleep(seconds) if sleeper is None else await sleeper(seconds)

    if read_state is None and read_text is None:
        raise ValueError("poll_until_stable needs read_text or read_state")

    start = clock()
    previous: Optional[str] = None
    first_seen_at: Optional[float] = None
    stable_count = 0
    stable_for_s = max(0.0, float(stable_for_ms) / 1000.0)
    while True:
        remaining = timeout_s - (clock() - start)
        if remaining <= 0:
            raise ResponseTimeoutError(
                f"text-stability not reached within {timeout_s:.0f}s",
                details={"required_polls": required_polls, "last_text_chars": len(previous or "")},
            )
        if read_state is not None:
            text, fingerprint = await read_state()
            current = clean_response_text(text)
            marker = normalize_fingerprint(fingerprint)
        else:
            current = clean_response_text(await read_text())
            marker = normalize_fingerprint(current)
        now = clock()
        if marker and previous == marker:
            stable_count += 1
        elif marker:
            stable_count = 1
            first_seen_at = now
        else:
            stable_count = 0
            first_seen_at = None
        previous = marker or None
        elapsed_stable_s = (now - first_seen_at) if first_seen_at is not None else 0.0
        if current and stable_count >= required_polls and elapsed_stable_s >= stable_for_s:
            holding = False
            if hold_gate is not None:
                try:
                    holding = bool(await hold_gate())
                except Exception:
                    holding = False  # a failing gate must never break the loop
            if not holding:
                if verdict is not None:
                    verdict.clear()
                    verdict.update({"stable_elapsed_s": elapsed_stable_s, "via_grace": False})
                return current
            if stall_grace_s > 0 and first_seen_at is not None and now - first_seen_at >= stall_grace_s:
                # The indicator is stale, not live: the content has not moved
                # for a third of a minute. Accept it (never a blind sleep).
                if verdict is not None:
                    verdict.clear()
                    verdict.update({"stable_elapsed_s": elapsed_stable_s, "via_grace": True})
                return current
        await _sleep(min(poll_interval_s, max(remaining, 0.0)))


# ---------------------------------------------------------------------------
# Browser-side primary signal (JS snippets are JSON-embedded selectors)
# ---------------------------------------------------------------------------

_INSTALL_OBSERVER_JS = """
() => {
  if (window.__nsObserverInstalled) { return true; }
  const mark = () => { window.__nsLastMutation = Date.now(); };
  mark();
  const target = document.querySelector('main') || document.body || document.documentElement;
  if (target && window.MutationObserver) {
    new MutationObserver(mark).observe(target, {
      subtree: true, childList: true, characterData: true
    });
  }
  window.__nsObserverInstalled = true;
  return true;
}
"""


def _build_primary_check_js(
    container_alternatives: Sequence[str],
    stop_alternatives: Sequence[str],
    send_alternatives: Sequence[str] = (),
    dom_quiet_ms: int = DOM_QUIET_MS,
) -> str:
    """Predicate for ``page.wait_for_function``: response present + page quiet
    + stop button gone + send button re-enabled (when present).

    Visibility uses ``getClientRects()`` + computed style — NOT
    ``offsetParent``, which is ``null`` for ``position: fixed`` elements.
    """
    css_containers = css_only_alternatives(container_alternatives)
    css_stops = css_only_alternatives(stop_alternatives)
    css_sends = css_only_alternatives(send_alternatives)
    return (
        "() => {\n"
        "  const nsVisible = (node) => {\n"
        "    if (!node.getClientRects || !node.getClientRects().length) { return false; }\n"
        "    const style = window.getComputedStyle(node);\n"
        "    return style.display !== 'none' && style.visibility !== 'hidden'\n"
        "      && style.opacity !== '0';\n"
        "  };\n"
        "  const safeQueryAll = (sel) => {\n"
        "    try { return document.querySelectorAll(sel); } catch (e) { return []; }\n"
        "  };\n"
        "  const containers = " + json.dumps(list(css_containers)) + ";\n"
        "  let el = null;\n"
        "  for (const sel of containers) {\n"
        "    const els = safeQueryAll(sel);\n"
        "    if (els.length) { el = els[els.length - 1]; break; }\n"
        "  }\n"
        "  if (!el) { return false; }\n"
        "  const text = (el.innerText || el.textContent || '').trim();\n"
        "  if (!text) { return false; }\n"
        "  const last = window.__nsLastMutation || 0;\n"
        f"  if (Date.now() - last < {int(dom_quiet_ms)}) {{ return false; }}\n"
        "  const stops = " + json.dumps(list(css_stops)) + ";\n"
        "  for (const sel of stops) {\n"
        "    for (const btn of safeQueryAll(sel)) {\n"
        "      if (nsVisible(btn)) { return false; }\n"
        "    }\n"
        "  }\n"
        "  const sends = " + json.dumps(list(css_sends)) + ";\n"
        "  if (stops.length === 0) {\n"
        "    for (const sel of sends) {\n"
        "      const btns = safeQueryAll(sel);\n"
        "      if (btns.length) {\n"
        "        const btn = btns[0];\n"
        "        if (btn.disabled || btn.getAttribute('aria-disabled') === 'true') { return false; }\n"
        "        break;\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "  return true;\n"
        "}"
    )


_READ_TEXT_JS = """
(alternatives) => {
  for (const sel of alternatives) {
    const els = document.querySelectorAll(sel);
    if (els.length) {
      const el = els[els.length - 1];
      return (el.innerText || el.textContent || '') || '';
    }
  }
  return '';
}
"""

#: One round-trip cleaner for the LAST response container, shared by text,
#: fingerprint and rich-HTML capture.
#:
#: Real sites put chrome INSIDE the assistant container: Duck.ai renders a
#: screen-reader-only <h3>Duck.ai said</h3>, a live "Generating response"
#: status, and an action bar that must never reach a saved summary. The clone
#: keeps only answer content:
#:
#:   * controls/media/embeds, ``[aria-hidden="true"]``, status/timer roles and
#:     the message action bar are removed;
#:   * so is EVERY visually hidden node (no layout box, or a ≤1×1 clipped
#:     box) — the generic shape of sr-only text;
#:   * ``[aria-live]`` subtrees are KEPT (the answer may stream inside one);
#:     only the attribute is dropped.
#:
#: `text` walks original/clone in parallel and turns block boundaries into
#: newlines (``innerText`` respects CSS, which jsdom-free tests cannot);
#: `content` is the same text, so the fingerprint ignores chrome by design.
_CLEAN_RESPONSE_JS = r"""
(alternatives) => {
  const containers = alternatives;
  let el = null;
  for (const sel of containers) {
    const els = document.querySelectorAll(sel);
    if (els.length) { el = els[els.length - 1]; break; }
  }
  if (!el) { return { text: '', content: '', html: '' }; }
  // jsdom has no layout engine: every element reports 0x0 and no client
  // rects. Layout-based hiding is therefore applied ONLY when the document
  // actually has a layout box (a real browser), otherwise the style-based
  // sr-only markers still work and nothing else is dropped.
  const hasLayout = !!(document.body &&
    (document.body.offsetWidth > 0 || document.body.offsetHeight > 0));
  const hidden = (node) => {
    try {
      const style = (node.ownerDocument && node.ownerDocument.defaultView)
        ? node.ownerDocument.defaultView.getComputedStyle(node) : null;
      if (style) {
        if (style.display === 'none' || style.visibility === 'hidden') { return true; }
        if (style.clipPath && style.clipPath.indexOf('inset(50%)') !== -1) { return true; }
        if (style.clip && style.clip !== 'auto' && style.clip.indexOf('rect(0px') === 0) { return true; }
        if (style.position === 'absolute' && parseFloat(style.width) <= 1 && parseFloat(style.height) <= 1) { return true; }
      }
      if (hasLayout) {
        if (!node.getClientRects || node.getClientRects().length === 0) { return true; }
        if (node.offsetWidth <= 1 && node.offsetHeight <= 1) { return true; }
      }
    } catch (e) { return false; }
    return false;
  };
  const BLOCK = { P: 1, DIV: 1, LI: 1, H1: 1, H2: 1, H3: 1, H4: 1, H5: 1, H6: 1,
                  PRE: 1, TR: 1, BLOCKQUOTE: 1, SECTION: 1, ARTICLE: 1, TABLE: 1,
                  UL: 1, OL: 1, FIGCAPTION: 1, DL: 1, DT: 1, DD: 1, HEADER: 1, FOOTER: 1 };
  const SKIP = { BUTTON: 1, SVG: 1, IMG: 1, PICTURE: 1, VIDEO: 1, AUDIO: 1, CANVAS: 1,
                 IFRAME: 1, FORM: 1, INPUT: 1, TEXTAREA: 1, SELECT: 1, STYLE: 1,
                 SCRIPT: 1, LINK: 1, META: 1, TEMPLATE: 1, DIALOG: 1, NOSCRIPT: 1, TIME: 1 };
  // Transient status text rendered inside a live region (Duck.ai's visible
  // "Generating response" heading). Only a node whose ENTIRE text is one of
  // these short phrases is dropped — an answer that merely mentions the
  // phrase is untouched.
  const STATUS = ['generating response', 'generating', 'thinking', 'thinking…',
                  'thinking...', 'searching', 'searching the web', 'reading',
                  'responding', 'loading'];
  const isStatus = (node) => {
    const text = (node.textContent || '').trim().toLowerCase();
    return text.length > 0 && text.length <= 40 && STATUS.indexOf(text) !== -1;
  };
  const walkText = (copy, out) => {
    for (let i = 0; i < copy.childNodes.length; i += 1) {
      const node = copy.childNodes[i];
      if (node.nodeType === 3) { out.push(node.nodeValue || ''); continue; }
      if (node.nodeType !== 1) { continue; }
      const tag = node.tagName;
      if (SKIP[tag]) { continue; }
      if (tag === 'BR') { out.push('\n'); continue; }
      const block = BLOCK[tag];
      if (block) { out.push('\n'); }
      walkText(node, out);
      if (block) { out.push('\n'); }
    }
  };
  const clone = el.cloneNode(true);
  const cloneToOrig = new Map();
  (function pair(a, b) {
    for (let i = 0; i < a.children.length && i < b.children.length; i += 1) {
      cloneToOrig.set(b.children[i], a.children[i]);
      pair(a.children[i], b.children[i]);
    }
  })(el, clone);
  const strip = (root) => {
    const all = root.querySelectorAll('*');
    for (let i = 0; i < all.length; i += 1) {
      const node = all[i];
      const source = cloneToOrig.get(node) || node;
      const role = (node.getAttribute && node.getAttribute('role')) || '';
      if (SKIP[node.tagName] || node.hasAttribute('data-message-actions')
          || node.getAttribute('aria-hidden') === 'true'
          || role === 'status' || role === 'timer' || isStatus(node)) {
        node.remove(); continue;
      }
      if (hidden(source)) { node.remove(); continue; }
      if (node.hasAttribute('aria-live')) { node.removeAttribute('aria-live'); }
    }
    return root;
  };
  strip(clone);
  const out = [];
  walkText(clone, out);
  let text = out.join('');
  text = text.replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
  return { text: text, content: text, html: (clone.innerHTML || '').trim() };
}
"""


async def _clean_response(page: Any, container_alternatives: Sequence[str]) -> Optional[dict]:
    """Cleaned ``{text, content, html}`` of the last response, or None.

    None means "the cleaner could not run" (jsdom-free fakes, exotic
    embeddings) — callers then fall back to the legacy readers, so a chapter
    can never fail because of the cleaner.
    """
    try:
        raw = await page.evaluate(_CLEAN_RESPONSE_JS, list(container_alternatives))
    except Exception:
        return None
    if not isinstance(raw, dict):
        return None
    return {
        "text": clean_response_text(raw.get("text") or ""),
        "content": normalize_fingerprint(raw.get("content") or ""),
        "html": raw.get("html") or "",
    }

#: True when any stop-button alternative currently matches a VISIBLE element
#: (same getClientRects/computed-style visibility rule as the primary
#: predicate — fixed-position composers must be seen). The stability
#: fallback and the confirmation pass consult this so a mid-stream stall
#: (text unchanged for a few polls) can never be mistaken for completion.
_STOP_VISIBLE_JS = """
(alternatives) => {
  for (const sel of alternatives) {
    for (const node of document.querySelectorAll(sel)) {
      if (!node.getClientRects || !node.getClientRects().length) { continue; }
      const style = window.getComputedStyle(node);
      if (style.display !== 'none' && style.visibility !== 'hidden'
          && style.opacity !== '0') {
        return true;
      }
    }
  }
  return false;
}
"""

#: Rich capture: clone the LAST response container, strip non-content nodes
#: (chrome, media, controls) and return its innerHTML. The site renders the
#: model's answer as real DOM (headings, lists, bold, tables) — cloning the
#: RENDERED structure is exactly what "replicate the formatting verbatim"
#: means. The returned fragment is NOT trusted: it is re-sanitized server-side
#: (``rich_text.sanitize_rich_html``) before anything stores or renders it.
_READ_HTML_JS = """
(alternatives) => {
  for (const sel of alternatives) {
    const els = document.querySelectorAll(sel);
    if (els.length) {
      const el = els[els.length - 1];
      const clone = el.cloneNode(true);
      const drop = clone.querySelectorAll(
        'button, svg, img, picture, video, audio, canvas, iframe, form, ' +
        'input, textarea, select, style, script, link, meta, template, dialog'
      );
      drop.forEach((n) => n.remove());
      clone.querySelectorAll('[aria-hidden="true"]').forEach((n) => n.remove());
      return clone.innerHTML || '';
    }
  }
  return '';
}
"""


async def read_last_response_text(page: Any, container_alternatives: Sequence[str]) -> str:
    """Plain text of the LAST response container, via one ``page.evaluate``.

    Any evaluate failure reads as "" (the stability loop simply keeps
    polling); a missing element is not fatal here. Uses the shared cleaner
    so sr-only headings / status text never reach a saved summary.
    """
    cleaned = await _clean_response(page, container_alternatives)
    if cleaned is not None:
        return cleaned["text"]
    try:
        raw = await page.evaluate(_READ_TEXT_JS, list(container_alternatives))
    except Exception:
        return ""
    return clean_response_text(raw or "")


#: Plain text PLUS a content-only fingerprint of the same container, in one
#: round-trip. ``text`` feeds the saved summary; ``content`` (the clone with
#: volatile chrome removed) feeds stability so a blinking caret or a live
#: "thinking" timer can never keep a finished answer looking like it grows.
_READ_RESPONSE_STATE_JS = """
(alternatives) => {
  for (const sel of alternatives) {
    const els = document.querySelectorAll(sel);
    if (els.length) {
      const el = els[els.length - 1];
      const text = (el.innerText || el.textContent || '') || '';
      const clone = el.cloneNode(true);
      const drop = clone.querySelectorAll(
        'button, svg, img, picture, video, audio, canvas, iframe, form, ' +
        'input, textarea, select, style, script, link, meta, template, dialog, ' +
        'time, [aria-hidden=\"true\"], [role=\"status\"], [role=\"timer\"], [aria-live]'
      );
      drop.forEach((n) => n.remove());
      return { text: text, content: (clone.textContent || '') || '' };
    }
  }
  return { text: '', content: '' };
}
"""


async def read_response_state(page: Any, container_alternatives: Sequence[str]) -> tuple:
    """``(text, content_fingerprint)`` of the last response container.

    Uses the lightweight ``_READ_RESPONSE_STATE_JS`` first (no per-node
    layout reflows during 500 ms stability polling), falling back to
    ``_clean_response`` when needed. Any failure reads as ``("", "")``.
    """
    try:
        raw = await page.evaluate(_READ_RESPONSE_STATE_JS, list(container_alternatives))
    except Exception:
        raw = None
    if isinstance(raw, dict):
        text = clean_response_text(raw.get("text") or "")
        fp = normalize_fingerprint(raw.get("content") or "")
        if text or fp:
            return text, fp
    elif isinstance(raw, str) and raw:
        text = clean_response_text(raw)
        return text, normalize_fingerprint(raw)
    cleaned = await _clean_response(page, container_alternatives)
    if cleaned is not None:
        return cleaned["text"], cleaned["content"]
    return "", ""


#: True when a completion affordance the site renders ONLY on a finished turn
#: (copy / regenerate actions) is visible INSIDE the last response container.
#: Scoped to that container on purpose: the same buttons exist on every older
#: message, and a page-wide probe would declare completion on an old turn.
_AFFORDANCE_IN_LAST_JS = """
(args) => {
  const containers = args[0];
  const affordances = args[1];
  let el = null;
  for (const sel of containers) {
    const els = document.querySelectorAll(sel);
    if (els.length) { el = els[els.length - 1]; break; }
  }
  if (!el) { return false; }
  const scope = (el.closest && el.closest('[data-testid^="conversation-turn-"], article'))
    || (el.parentElement && el.parentElement.parentElement)
    || el.parentElement
    || el;
  const nsVisible = (node) => {
    if (!node.getClientRects || !node.getClientRects().length) { return false; }
    const style = window.getComputedStyle(node);
    return style.display !== 'none' && style.visibility !== 'hidden'
      && style.opacity !== '0';
  };
  for (const sel of affordances) {
    for (const node of scope.querySelectorAll(sel)) {
      if (nsVisible(node)) { return true; }
    }
  }
  return false;
}
"""


async def completion_affordance_visible(
    page: Any,
    container_alternatives: Sequence[str],
    affordance_alternatives: Sequence[str],
) -> bool:
    """True when a finished-turn affordance is visible in the last container."""
    if not affordance_alternatives:
        return False
    try:
        raw = await page.evaluate(
            _AFFORDANCE_IN_LAST_JS,
            [list(container_alternatives), list(affordance_alternatives)],
        )
    except Exception:
        return False
    return bool(raw)


async def stop_button_visible(page: Any, stop_alternatives: Sequence[str]) -> bool:
    """True when a still-generating indicator is on screen right now.

    Any evaluate failure reads as False (a dead page cannot be generating);
    an empty alternatives list is trivially False.
    """
    if not stop_alternatives:
        return False
    try:
        raw = await page.evaluate(_STOP_VISIBLE_JS, list(stop_alternatives))
    except Exception:
        return False
    return bool(raw)


async def read_last_response_html(page: Any, container_alternatives: Sequence[str]) -> str:
    """Rendered innerHTML of the LAST response container (rich capture).

    Same contract as :func:`read_last_response_text`: any failure reads as ""
    and never raises. Callers sanitize the result (``rich_text``) before
    storing or rendering it — the raw fragment is untrusted site content.
    """
    cleaned = await _clean_response(page, container_alternatives)
    if cleaned is not None:
        return (cleaned["html"] or "").strip()
    try:
        raw = await page.evaluate(_READ_HTML_JS, list(container_alternatives))
    except Exception:
        return ""
    if not isinstance(raw, str):
        return ""
    return raw.strip()


async def send_button_disabled(page: Any, send_alternatives: Sequence[str]) -> bool:
    """True when a matched send button is currently disabled (still generating)."""
    css_sends = css_only_alternatives(send_alternatives)
    if not css_sends:
        return False
    js = """(alternatives) => {
      for (const sel of alternatives) {
        try {
          const btns = document.querySelectorAll(sel);
          if (btns.length) {
            const btn = btns[0];
            return !!(btn.disabled || (btn.getAttribute && btn.getAttribute('aria-disabled') === 'true'));
          }
        } catch (e) {}
      }
      return false;
    }"""
    try:
        return bool(await page.evaluate(js, list(css_sends)))
    except Exception:
        return False


def dom_html_to_markdown(html: str) -> str:
    """Convert sanitized/rendered assistant HTML into Markdown, preserving structure."""
    if not html or not html.strip():
        return ""
    from bs4 import BeautifulSoup, NavigableString, Tag

    soup = BeautifulSoup(html, "html.parser")

    def _inline(node: Any) -> str:
        if isinstance(node, NavigableString):
            return str(node)
        if not isinstance(node, Tag):
            return ""
        name = node.name.lower()
        if name == "br":
            return "\n"
        inner = "".join(_inline(child) for child in node.children)
        if name in ("strong", "b"):
            return f"**{inner.strip()}**" if inner.strip() else ""
        if name in ("em", "i"):
            return f"*{inner.strip()}*" if inner.strip() else ""
        if name == "code" and (not node.parent or node.parent.name.lower() != "pre"):
            return f"`{inner}`"
        if name == "a":
            href = (node.get("href") or "").strip()
            label = inner.strip() or href
            return f"[{label}]({href})" if href else label
        return inner

    blocks: list[str] = []

    def _walk(node: Any) -> None:
        if isinstance(node, NavigableString):
            txt = str(node).strip()
            if txt:
                blocks.append(txt)
            return
        if not isinstance(node, Tag):
            return
        name = node.name.lower()
        if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(name[1])
            txt = "".join(_inline(c) for c in node.children).strip()
            if txt:
                blocks.append(f"{'#' * level} {txt}")
            return
        if name == "pre":
            code_tag = node.find("code")
            code_txt = (code_tag.get_text() if code_tag else node.get_text()).strip("\n")
            blocks.append(f"```\n{code_txt}\n```")
            return
        if name == "blockquote":
            txt = "".join(_inline(c) for c in node.children).strip()
            if txt:
                blocks.append("\n".join(f"> {line}" for line in txt.splitlines()))
            return
        if name in ("ul", "ol"):
            lines: list[str] = []
            for idx, li in enumerate(node.find_all("li", recursive=False), start=1):
                item_txt = "".join(_inline(c) for c in li.children).strip()
                if item_txt:
                    prefix = f"{idx}." if name == "ol" else "-"
                    lines.append(f"{prefix} {item_txt}")
            if lines:
                blocks.append("\n".join(lines))
            return
        if name == "table":
            rows_md: list[str] = []
            for r_idx, tr in enumerate(node.find_all("tr")):
                cells = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                if cells:
                    rows_md.append("| " + " | ".join(cells) + " |")
                    if r_idx == 0:
                        rows_md.append("| " + " | ".join("---" for _ in cells) + " |")
            if rows_md:
                blocks.append("\n".join(rows_md))
            return
        if name in ("p", "div", "section", "article"):
            # If the container holds nested block children, recurse; else render inline.
            has_block_child = any(
                isinstance(c, Tag)
                and c.name.lower()
                in ("p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "pre", "blockquote", "table")
                for c in node.children
            )
            if has_block_child:
                for c in node.children:
                    _walk(c)
            else:
                txt = "".join(_inline(c) for c in node.children).strip()
                if txt:
                    blocks.append(txt)
            return
        for c in node.children:
            _walk(c)

    for child in soup.children:
        _walk(child)

    result = "\n\n".join(b for b in blocks if b)
    result = re.sub(r"\n{3,}", "\n\n", result).strip()
    return result


async def capture_via_copy_button(
    page: Any,
    container_alternatives: Sequence[str],
    copy_alternatives: Sequence[str],
) -> str:
    """Click the last response's copy button and capture the copied markdown/text."""
    if not copy_alternatives:
        return ""
    match = await locate_first(page, copy_alternatives, prefer_visible=True)
    if not match.ok or not match.visible:
        return ""
    css_containers = css_only_alternatives(container_alternatives)
    css_copies = css_only_alternatives(copy_alternatives)
    # Install clipboard writeText capture hook (non-destructive, does not touch OS clipboard).
    hook_js = """() => {
      window.__nsCopiedText = null;
      if (navigator.clipboard && !navigator.clipboard.__nsWrapped) {
        const orig = navigator.clipboard.writeText ? navigator.clipboard.writeText.bind(navigator.clipboard) : null;
        navigator.clipboard.writeText = (txt) => {
          window.__nsCopiedText = String(txt || '');
          return orig ? orig(txt).catch(() => {}) : Promise.resolve();
        };
        navigator.clipboard.__nsWrapped = true;
      }
      return true;
    }"""
    try:
        await page.evaluate(hook_js)
    except Exception:
        pass

    clicked = False
    if css_containers and css_copies:
        try:
            clicked = bool(
                await page.evaluate(
                    """(args) => {
                      const [containers, copies] = args;
                      let container = null;
                      for (const sel of containers) {
                        try {
                          const els = document.querySelectorAll(sel);
                          if (els.length) { container = els[els.length - 1]; break; }
                        } catch (e) {}
                      }
                      const scope = container
                        ? ((container.closest && container.closest('[data-testid^="conversation-turn-"], article'))
                           || (container.parentElement && container.parentElement.parentElement)
                           || container.parentElement
                           || container)
                        : document;
                      for (const sel of copies) {
                        try {
                          const btns = scope.querySelectorAll(sel);
                          if (btns.length) {
                            btns[btns.length - 1].click();
                            return true;
                          }
                        } catch (e) {}
                      }
                      return false;
                    }""",
                    [list(css_containers), list(css_copies)],
                )
            )
        except Exception:
            clicked = False

    if not clicked:
        match = await locate_first(page, copy_alternatives, prefer_visible=True)
        if match.ok and match.locator is not None:
            try:
                await match.locator.last.click(timeout=1500)
                clicked = True
            except Exception:
                clicked = False

    if not clicked:
        return ""

    try:
        captured = await page.evaluate(
            """async () => {
              if (typeof window.__nsCopiedText === 'string' && window.__nsCopiedText.trim()) {
                return window.__nsCopiedText;
              }
              try {
                if (navigator.clipboard && navigator.clipboard.readText) {
                  return await navigator.clipboard.readText();
                }
              } catch (e) {}
              return '';
            }"""
        )
        if isinstance(captured, str) and captured.strip():
            return clean_response_text(captured)
    except Exception:
        pass
    return ""


async def extract_response_content(
    page: Any,
    container_alternatives: Sequence[str],
    copy_alternatives: Sequence[str] = (),
    *,
    strategy: str = "auto",
    fallback_text: str = "",
) -> tuple[str, str]:
    """Return ``(text, rich_html)`` using copy button OR DOM markdown/text."""
    rich_html = await read_last_response_html(page, container_alternatives)

    if strategy in ("copy_then_dom", "auto") and copy_alternatives:
        copied = await capture_via_copy_button(page, container_alternatives, copy_alternatives)
        if copied:
            return copied, rich_html

    if strategy in ("dom_markdown", "copy_then_dom") and rich_html:
        md = dom_html_to_markdown(rich_html)
        if md:
            return clean_response_text(md), rich_html

    if strategy == "auto" and rich_html and re.search(r"<(h[1-6]|pre|ul|ol|strong|em|blockquote|table)\b", rich_html, re.I):
        md = dom_html_to_markdown(rich_html)
        if md:
            return clean_response_text(md), rich_html

    if fallback_text:
        return clean_response_text(fallback_text), rich_html
    plain = await read_last_response_text(page, container_alternatives)
    return plain, rich_html


async def _primary_wait(
    page: Any,
    container_alternatives: Sequence[str],
    stop_alternatives: Sequence[str],
    timeout_ms: int,
    *,
    send_alternatives: Sequence[str] = (),
    dom_quiet_ms: int = DOM_QUIET_MS,
) -> None:
    """Primary signal: install the observer, then wait for the predicate.

    Raises whatever Playwright raises on timeout/closed page — the race
    harness treats that as "primary unavailable".
    """
    await page.evaluate(_INSTALL_OBSERVER_JS)
    expression = _build_primary_check_js(
        container_alternatives,
        stop_alternatives,
        send_alternatives=send_alternatives,
        dom_quiet_ms=dom_quiet_ms,
    )
    await page.wait_for_function(expression, timeout=timeout_ms, polling=PRIMARY_POLLING_MS)


async def _stability_wait(
    page: Any,
    container_alternatives: Sequence[str],
    stop_alternatives: Sequence[str],
    required_polls: int,
    poll_interval_s: float,
    timeout_s: float,
    clock: Optional[Clock],
    sleeper: Optional[Sleeper],
    completion_alternatives: Sequence[str] = (),
    stall_grace_s: float = 0.0,
    send_alternatives: Sequence[str] = (),
    stable_for_ms: int = 0,
) -> tuple:
    """Fallback signal bound to a real page (state reader = evaluate-based)."""
    last = {"fingerprint": ""}

    async def _read_state() -> tuple:
        text, fingerprint = await read_response_state(page, container_alternatives)
        last["fingerprint"] = fingerprint
        return text, fingerprint

    async def _hold() -> bool:
        if stop_alternatives and await stop_button_visible(page, stop_alternatives):
            if completion_alternatives and await completion_affordance_visible(
                page, container_alternatives, completion_alternatives
            ):
                return False  # finished turn: the indicator is stale
            return True
        if not stop_alternatives and send_alternatives and await send_button_disabled(page, send_alternatives):
            if completion_alternatives and await completion_affordance_visible(
                page, container_alternatives, completion_alternatives
            ):
                return False
            return True
        return False

    use_gate = bool(stop_alternatives or send_alternatives)
    verdict: dict = {}
    text = await poll_until_stable(
        read_state=_read_state,
        required_polls=required_polls,
        poll_interval_s=poll_interval_s,
        timeout_s=timeout_s,
        clock=clock,
        sleeper=sleeper,
        hold_gate=_hold if use_gate else None,
        stall_grace_s=stall_grace_s if use_gate else 0.0,
        stable_for_ms=stable_for_ms,
        verdict=verdict,
    )
    return text, last["fingerprint"], verdict


async def wait_for_response_complete(
    page: Any,
    *,
    container_alternatives: Sequence[str],
    stop_alternatives: Sequence[str] = (),
    completion_alternatives: Sequence[str] = (),
    send_alternatives: Sequence[str] = (),
    required_polls: int = 3,
    poll_interval_ms: int = POLL_INTERVAL_MS,
    timeout_ms: int = RESPONSE_TIMEOUT_MS,
    clock: Optional[Clock] = None,
    sleeper: Optional[Sleeper] = None,
    confirm_quiet_s: Optional[float] = None,
    stall_grace_s: Optional[float] = None,
    stable_for_ms: int = 0,
    dom_quiet_ms: int = DOM_QUIET_MS,
    completion_strategy: str = "auto",
) -> str:
    """Wait for the AI response to finish and return its clean text.

    Combines signals (stop-button disappears, send button re-enabled,
    response text stable for N polls / N ms, mutation-observer idle, hard
    timeout) without any blind fixed-time sleep on the response path.
    """
    clock = clock or time.monotonic
    confirm_s = CONFIRM_QUIET_S if confirm_quiet_s is None else confirm_quiet_s
    grace_s = STALL_GRACE_S if stall_grace_s is None else stall_grace_s

    async def _sleep(seconds: float) -> None:
        await asyncio.sleep(seconds) if sleeper is None else await sleeper(seconds)

    started = clock()
    while True:
        remaining_s = timeout_ms / 1000.0 - (clock() - started)
        if remaining_s <= 0:
            raise await _probe_timeout(
                page, container_alternatives, stop_alternatives, timeout_ms, required_polls
            )
        try:
            winner_text, winner_fp, winner_source, winner_verdict = await _race_completion_signals(
                page,
                container_alternatives,
                stop_alternatives,
                required_polls=required_polls,
                poll_interval_ms=poll_interval_ms,
                remaining_s=remaining_s,
                clock=clock,
                sleeper=sleeper,
                completion_alternatives=completion_alternatives,
                stall_grace_s=grace_s,
                send_alternatives=send_alternatives,
                stable_for_ms=stable_for_ms,
                dom_quiet_ms=dom_quiet_ms,
                completion_strategy=completion_strategy,
            )
        except ResponseTimeoutError:
            raise await _probe_timeout(
                page, container_alternatives, stop_alternatives, timeout_ms, required_polls
            )
        if confirm_s <= 0 or winner_source == "observer":
            return winner_text

        # Reactive confirmation check (no blind fixed sleep): if a finished-turn
        # affordance is already visible, verify once immediately; otherwise poll
        # at the stability cadence so mid-stream growth rejects immediately.
        if completion_alternatives and await completion_affordance_visible(
            page, container_alternatives, completion_alternatives
        ):
            _text_now, fp_now = await read_response_state(page, container_alternatives)
            if fp_now and fp_now != winner_fp:
                continue
            if not fp_now and winner_fp:
                if len(winner_text.strip()) >= 40:
                    return winner_text
                continue
            return winner_text

        confirm_deadline = min(clock() + confirm_s, started + timeout_ms / 1000.0)
        grew = False
        while True:
            await _sleep(min(poll_interval_ms / 1000.0, max(confirm_deadline - clock(), 0.0)))
            _text_now, fp_now = await read_response_state(page, container_alternatives)
            if fp_now and fp_now != winner_fp:
                grew = True
                break
            if not fp_now and winner_fp:
                if len(winner_text.strip()) >= 40:
                    return winner_text
                grew = True
                break
            if completion_alternatives and await completion_affordance_visible(
                page, container_alternatives, completion_alternatives
            ):
                break
            if clock() >= confirm_deadline:
                # No finished-turn affordance: a stable-text pause while a
                # stop/stop-generating control is STILL UP is a reasoning /
                # "thinking" phase, not completion — re-race (the stability
                # hold-gate keeps it honest) instead of saving a stub. A
                # stall-grace accept is exempt: its text was already frozen
                # for the whole grace window, so the indicator is the known
                # stale kind, not a live stream.
                if (
                    not winner_verdict.get("via_grace")
                    and stop_alternatives
                    and await stop_button_visible(page, stop_alternatives)
                ):
                    grew = True
                break
        if grew:
            continue
        return winner_text


def _timeout_details(text_len: int, stop_visible: bool, required_polls: int) -> dict:
    """Classified cause for a timeout (diagnostics, never user-facing logic)."""
    if text_len <= 0:
        cause = "no_response"
    elif stop_visible:
        cause = "generating_indicator_never_cleared"
    else:
        cause = "text_never_stable"
    return {
        "required_polls": required_polls,
        "cause": cause,
        "last_text_chars": text_len,
        "stop_visible": stop_visible,
    }


async def _probe_timeout(
    page: Any,
    container_alternatives: Sequence[str],
    stop_alternatives: Sequence[str],
    timeout_ms: int,
    required_polls: int,
) -> ResponseTimeoutError:
    """Build the timeout error, probing the page once for a real cause.

    The probe is bounded by the page's default timeout and best-effort: a
    dead page simply classifies as ``no_response``.
    """
    text_len = 0
    stop_visible = False
    try:
        text, _fingerprint = await read_response_state(page, container_alternatives)
        text_len = len(text)
    except Exception:
        pass
    try:
        stop_visible = await stop_button_visible(page, stop_alternatives)
    except Exception:
        pass
    return ResponseTimeoutError(
        f"response not detected within {timeout_ms} ms",
        details=_timeout_details(text_len, stop_visible, required_polls),
    )


async def _race_completion_signals(
    page: Any,
    container_alternatives: Sequence[str],
    stop_alternatives: Sequence[str],
    *,
    required_polls: int,
    poll_interval_ms: int,
    remaining_s: float,
    clock: Optional[Clock],
    sleeper: Optional[Sleeper],
    completion_alternatives: Sequence[str] = (),
    stall_grace_s: float = 0.0,
    send_alternatives: Sequence[str] = (),
    stable_for_ms: int = 0,
    dom_quiet_ms: int = DOM_QUIET_MS,
    completion_strategy: str = "auto",
) -> tuple:
    """One round of the primary/fallback race; returns ``(text, fingerprint, verdict)``."""
    timeout_s = max(remaining_s, 0.0)
    started = (clock or time.monotonic)()
    primary_task: Optional[asyncio.Task] = None
    use_primary = completion_strategy != "stability"
    use_stability = completion_strategy != "observer"
    stability_task: Optional[asyncio.Task] = (
        asyncio.ensure_future(
            _stability_wait(
                page,
                container_alternatives,
                stop_alternatives,
                max(1, required_polls),
                poll_interval_ms / 1000.0,
                timeout_s,
                clock,
                sleeper,
                completion_alternatives=completion_alternatives,
                stall_grace_s=stall_grace_s,
                send_alternatives=send_alternatives,
                stable_for_ms=stable_for_ms,
            )
        )
        if use_stability
        else None
    )
    winner_text: Optional[str] = None
    winner_fp: str = ""
    winner_source: str = "stability"
    winner_verdict: dict = {}
    failure: Optional[Exception] = None

    try:
        while winner_text is None:
            remaining = timeout_s - ((clock or time.monotonic)() - started)
            if remaining <= 0:
                if failure is None:
                    failure = ResponseTimeoutError(
                        f"response not detected within {int(timeout_s * 1000)} ms",
                        details={"required_polls": required_polls},
                    )
                raise failure
            if use_primary and primary_task is None:
                primary_task = asyncio.ensure_future(
                    _primary_wait(
                        page,
                        container_alternatives,
                        stop_alternatives,
                        int(remaining * 1000),
                        send_alternatives=send_alternatives,
                        dom_quiet_ms=dom_quiet_ms,
                    )
                )
            live = {t for t in (primary_task, stability_task) if t is not None and not t.done()}
            if not live:
                break
            done, _ = await asyncio.wait(live, timeout=max(remaining, 0.0), return_when=asyncio.FIRST_COMPLETED)
            if not done:
                continue  # loop re-checks the deadline
            for task in done:
                try:
                    result = await task
                except Exception as exc:  # noqa: BLE001 — signal failure = "signal unavailable"
                    if failure is None or isinstance(exc, ResponseTimeoutError):
                        failure = exc
                    continue
                if task is stability_task:
                    text_won, fp_won, verdict_won = result
                    winner_text = text_won or None
                    winner_fp = fp_won or ""
                    winner_source = "stability"
                    winner_verdict = verdict_won
                else:
                    # One read for both halves: the primary predicate only
                    # says "text present and quiet", so take text+fingerprint
                    # from the same snapshot.
                    text_won, fp_won = await read_response_state(page, container_alternatives)
                    winner_text = text_won or None
                    winner_fp = fp_won or ""
                    winner_source = "observer"
                    winner_verdict = {}
            if winner_text is None and not any(
                t is not None and not t.done() for t in (primary_task, stability_task)
            ):
                break  # both finished without yielding text
        if winner_text is None:
            if failure is None:
                failure = ResponseTimeoutError(
                    f"no completion signal within {int(timeout_s * 1000)} ms",
                    details={"required_polls": required_polls},
                )
            raise failure
    finally:
        for task in (primary_task, stability_task):
            if task is not None and not task.done():
                task.cancel()
        pending = [t for t in (primary_task, stability_task) if t is not None]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    if not winner_text:
        raise EmptyResponseError("response container held no text")
    return winner_text, winner_fp, winner_source, winner_verdict
