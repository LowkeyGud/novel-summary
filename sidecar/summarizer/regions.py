"""Region-scoped wall detection (Round 1, limit false-alarm fix).

The old detectors scanned page-wide ``innerText`` for markers like
"slow down" — so the novel text pasted into the conversation (a user turn)
or quoted inside the AI's reply could pause a healthy job with
``quota_exceeded``. The redesign rests on four rules:

1. **Regions, not the page.** Limit/cooldown/quota text is read ONLY from
   elements matched by a configurable ``limit_regions`` selector list
   (toasts, alerts, role=alert/status, dialogs, banners). When a profile
   configures none, a conservative default list applies.
2. **Messages are excluded everywhere.** Every probe excludes the message
   containers (user + assistant turns, ``response_container`` plus the
   configured ``message_container``) — prose inside the conversation can
   never trip a detector.
3. **No page-wide innerText decision.** Login/CAPTCHA/block text markers
   run against text collected OUTSIDE message containers, never against
   the whole body.
4. **Corroboration.** A region hit only counts when something else agrees:
   the composer is disabled/replaced, the hit sits in a modal dialog, or
   the response failed to complete (no assistant output growth inside the
   corroboration window).

All browser access funnels through two ``page.evaluate`` probes whose JS
carries stable marker strings (``__nsLimitRegions`` / ``__nsExcludedText``)
so fakes and exotic embeddings can answer them declaratively. Every probe
failure reads as "nothing found" — detection can never break a run.
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional, Sequence

from summarizer.locators import css_only_alternatives

#: Regions scanned for limit/cooldown/quota text when the provider profile
#: leaves ``selectors.limit_regions`` empty. Deliberately conservative:
#: alerts, dialogs, banners and toasts — NOT [role='status'] (a live region
#: a streaming reply may sit inside) and not free-text page areas.
DEFAULT_LIMIT_REGION_SELECTORS: Sequence[str] = (
    "[role='alert']",
    "[role='alertdialog']",
    "[role='dialog']",
    "dialog",
    ".toast",
    "[class*='toast' i]",
    "[class*='banner' i]",
)

#: Region text longer than this is conversation content, not a banner —
#: a limit toast/dialog is short. Long text is skipped before any marker
#: can match (protects against a reply rendered inside a region element).
MAX_REGION_TEXT_CHARS = 600

#: Snippet length recorded with a confirmed hit (job timeline / logs).
EVIDENCE_SNIPPET_CHARS = 200

#: How often the corroboration growth check samples the response.
CORROBORATION_SAMPLE_COUNT = 2
CORROBORATION_INTERVAL_S = 1.0

#: JS probe: collect visible limit-region elements OUTSIDE message
#: containers, plus the composer's disabled state for corroboration.
_LIMIT_REGIONS_JS = r"""
/* __nsLimitRegions */
(args) => {
  const out = { regions: [], input_disabled: false };
  const hasLayout = !!(document.body &&
    (document.body.offsetWidth > 0 || document.body.offsetHeight > 0));
  const nsVisible = (node) => {
    if (!hasLayout) { return true; }
    if (!node.getClientRects || !node.getClientRects().length) { return false; }
    const style = window.getComputedStyle(node);
    return style.display !== 'none' && style.visibility !== 'hidden'
      && style.opacity !== '0';
  };
  const excluded = (el) => {
    for (const sel of args.exclude) {
      try { if (el.closest(sel)) { return true; } } catch (e) {}
    }
    return false;
  };
  const seen = [];
  const overlaps = (el) => {
    for (const other of seen) {
      if (other === el || other.contains(el) || el.contains(other)) { return true; }
    }
    return false;
  };
  for (const sel of args.regions) {
    let els = [];
    try { els = document.querySelectorAll(sel); } catch (e) { continue; }
    for (const el of els) {
      if (excluded(el) || overlaps(el) || !nsVisible(el)) { continue; }
      const text = ((el.innerText || el.textContent || '') || '').trim();
      if (!text) { continue; }
      seen.push(el);
      out.regions.push({
        selector: sel,
        text: text.slice(0, 2000),
        visible: true,
        dialog: !!(el.closest && el.closest('dialog, [role=dialog], [role=alertdialog]')),
      });
    }
  }
  for (const sel of args.inputs) {
    let el = null;
    try { el = document.querySelector(sel); } catch (e) { continue; }
    if (!el) { continue; }
    if (el.disabled || el.readOnly
        || (el.getAttribute && el.getAttribute('aria-disabled') === 'true')) {
      out.input_disabled = true;
    }
    break;
  }
  return out;
}
"""

#: JS probe: visible text collected OUTSIDE the message containers (and
#: scripts/styles) — the ONLY text login/CAPTCHA/block markers may scan.
#: Visibility matters: a HIDDEN login wall (display:none) must read exactly
#: like it does in ``innerText`` — invisible — so the walker skips entire
#: hidden subtrees instead of using a detached clone (no layout there).
_EXCLUDED_TEXT_JS = r"""
/* __nsExcludedText */
(exclude) => {
  try {
    if (!document.body) { return ''; }
    const skipTags = { SCRIPT: 1, STYLE: 1, NOSCRIPT: 1, TEMPLATE: 1 };
    const chunks = [];
    const excluded = (el) => {
      for (const sel of exclude) {
        try { if (el.closest(sel)) { return true; } } catch (e) {}
      }
      return false;
    };
    const hidden = (el) => {
      if (el.hasAttribute && (el.hasAttribute('hidden')
          || el.getAttribute('aria-hidden') === 'true')) { return true; }
      let style = null;
      try { style = window.getComputedStyle(el); } catch (e) {}
      if (style && (style.display === 'none' || style.visibility === 'hidden'
          || style.opacity === '0')) { return true; }
      return false;
    };
    const walk = (node) => {
      if (!node) { return; }
      if (node.nodeType === 3) {
        const parent = node.parentElement;
        if (parent && !excluded(parent)) { chunks.push(node.nodeValue || ''); }
        return;
      }
      if (node.nodeType !== 1 || skipTags[node.tagName]) { return; }
      if (excluded(node) || hidden(node)) { return; }
      for (const child of node.childNodes) { walk(child); }
    };
    for (const child of document.body.childNodes) { walk(child); }
    return chunks.join(' ');
  } catch (e) {
    return '';
  }
}
"""


async def _safe_evaluate(page: Any, js: str, arg: Any) -> Any:
    evaluate = getattr(page, "evaluate", None)
    if not callable(evaluate):
        return None
    try:
        return await evaluate(js, arg)
    except Exception:
        return None


async def collect_limit_regions(
    page: Any,
    *,
    region_selectors: Sequence[str],
    exclude_selectors: Sequence[str] = (),
    input_selectors: Sequence[str] = (),
) -> dict:
    """``{"regions": [{selector, text, visible, dialog}], "input_disabled": bool}``.

    All arguments are CSS-only (semantic ``role=…`` alternatives are
    dropped — the JS probe is ``querySelectorAll``-based). Any failure
    yields the empty snapshot, never an exception.
    """
    args = {
        "regions": list(css_only_alternatives(list(region_selectors))),
        "exclude": list(css_only_alternatives(list(exclude_selectors))),
        "inputs": list(css_only_alternatives(list(input_selectors))),
    }
    raw = await _safe_evaluate(page, _LIMIT_REGIONS_JS, args)
    if not isinstance(raw, dict):
        return {"regions": [], "input_disabled": False}
    regions = raw.get("regions")
    if not isinstance(regions, list):
        regions = []
    return {
        "regions": [r for r in regions if isinstance(r, dict)],
        "input_disabled": bool(raw.get("input_disabled")),
    }


async def visible_text_excluding(page: Any, exclude_selectors: Sequence[str] = ()) -> str:
    """Visible text outside the given containers ("" on any failure).

    This replaces every page-wide ``innerText`` scan: the novel text pasted
    as a user turn lives inside the excluded containers and can never be
    read here.
    """
    args = list(css_only_alternatives(list(exclude_selectors)))
    raw = await _safe_evaluate(page, _EXCLUDED_TEXT_JS, args)
    return raw if isinstance(raw, str) else ""


async def response_is_growing(
    page: Any,
    read_state: Any,
    *,
    interval_s: float = CORROBORATION_INTERVAL_S,
    samples: int = CORROBORATION_SAMPLE_COUNT,
    sleeper: Any = None,
) -> bool:
    """True while the assistant output keeps changing inside the window.

    ``read_state`` is a callable returning ``(text, fingerprint)`` (the
    extractor's :func:`read_response_state`). Identical fingerprints across
    ``samples`` reads mean the output stopped growing — the corroboration
    half of "the response failed to complete". Probes that cannot read a
    fingerprint at all count as NOT growing (a page we cannot read state
    from cannot prove progress either).
    """
    sleep = sleeper or asyncio.sleep
    fingerprints: list[str] = []
    for index in range(max(1, samples)):
        if index:
            try:
                await sleep(interval_s)
            except Exception:
                pass
        try:
            _text, fingerprint = await read_state()
        except Exception:
            fingerprint = ""
        fingerprints.append(fingerprint or "")
    readable = [fp for fp in fingerprints if fp]
    if not readable:
        return False  # nothing readable — cannot prove growth
    return any(fp != readable[0] for fp in readable[1:])
