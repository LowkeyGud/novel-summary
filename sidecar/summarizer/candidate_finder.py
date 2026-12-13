"""Self-healing DOM candidate finder for Doctor v2 (Phase 2).

Inspects the live DOM (via ``page.evaluate``, with a BeautifulSoup HTML
fallback for test fakes) and proposes ranked replacement selectors for broken
or missing provider keys:
- ``input``: largest visible textarea / contenteditable / textbox
- ``send_button``: visible button nearest to the input composer
- ``response_container``: last assistant/reply message block
- ``stop_button``, ``completion_indicator``, ``new_chat_button``, ``login_indicator``
"""

from __future__ import annotations

from typing import Any, Dict, List

from contracts.entities import SelectorCandidate

_DISCOVER_CANDIDATES_JS = r"""
() => {
  const isVisible = (el) => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
      return false;
    }
    const rect = el.getBoundingClientRect ? el.getBoundingClientRect() : null;
    if (!rect) return true;
    return rect.width > 0 && rect.height > 0;
  };
  const rectOf = (el) => {
    if (!el || !el.getBoundingClientRect) return { left: 0, top: 0, width: 100, height: 30, right: 100, bottom: 30 };
    const r = el.getBoundingClientRect();
    return { left: r.left, top: r.top, width: r.width || 100, height: r.height || 30, right: r.right, bottom: r.bottom };
  };
  const cssEscape = (s) => String(s).replace(/['"\\]/g, '\\$&');
  const countMatches = (sel) => {
    try { return document.querySelectorAll(sel).length; } catch (e) { return 0; }
  };
  const buildSpecs = (el, roleHint) => {
    const specs = [];
    const tag = (el.tagName || '').toLowerCase();
    const aria = (el.getAttribute && el.getAttribute('aria-label')) || '';
    const ph = (el.getAttribute && el.getAttribute('placeholder')) || '';
    const testId = (el.getAttribute && (el.getAttribute('data-testid') || el.getAttribute('data-test-id'))) || '';
    const name = (el.getAttribute && el.getAttribute('name')) || '';
    const id = el.id || '';
    const type = (el.getAttribute && el.getAttribute('type')) || '';
    const text = (el.innerText || el.textContent || '').trim();

    if (aria) {
      specs.push({ selector: `${tag}[aria-label='${cssEscape(aria)}']`, strategy: 'aria', bonus: 25 });
      if (roleHint) {
        specs.push({ selector: `role=${roleHint}[name="${aria.replace(/"/g, '\\"')}"]`, strategy: 'role', bonus: 28, semanticCount: 1 });
      }
    }
    if (testId) {
      specs.push({ selector: `[data-testid='${cssEscape(testId)}']`, strategy: 'css', bonus: 24 });
    }
    if (ph) {
      specs.push({ selector: `${tag}[placeholder='${cssEscape(ph)}']`, strategy: 'placeholder', bonus: 20 });
    }
    if (name) {
      specs.push({ selector: `${tag}[name='${cssEscape(name)}']`, strategy: 'css', bonus: 18 });
    }
    if (id) {
      specs.push({ selector: `#${id}`, strategy: 'css', bonus: 16 });
    }
    if (roleHint === 'button' && text && text.length <= 32) {
      specs.push({ selector: `role=button[name="${text.replace(/"/g, '\\"')}"]`, strategy: 'role', bonus: 22, semanticCount: 1 });
    }
    if (tag === 'button' && type === 'submit') {
      specs.push({ selector: `button[type='submit']`, strategy: 'css', bonus: 14 });
    }
    const classes = Array.from(el.classList || []).filter((c) => c && !c.startsWith('hidden'));
    if (classes.length) {
      specs.push({ selector: `${tag}.${classes[0]}`, strategy: 'css', bonus: 10 });
    }
    if (el.getAttribute && el.getAttribute('contenteditable') === 'true') {
      specs.push({ selector: `${tag}[contenteditable='true']`, strategy: 'css', bonus: 12 });
    }
    if (tag === 'textarea') {
      specs.push({ selector: 'textarea', strategy: 'css', bonus: 8 });
    }
    return specs;
  };

  const out = {
    input: [],
    send_button: [],
    response_container: [],
    stop_button: [],
    completion_indicator: [],
    new_chat_button: [],
    login_indicator: []
  };

  // 1. Input candidates: largest visible editable box
  let bestInputRect = null;
  const inputNodes = Array.from(document.querySelectorAll(
    "textarea, [contenteditable='true'], [role='textbox'], input[type='text'], input[type='search'], input:not([type])"
  ));
  const inputScored = [];
  for (const el of inputNodes) {
    if (!isVisible(el) || el.disabled || el.readOnly) continue;
    const r = rectOf(el);
    const area = r.width * r.height;
    const tag = el.tagName.toLowerCase();
    let score = Math.min(100, area / 200) + (tag === 'textarea' ? 30 : 20);
    if (el.getAttribute('contenteditable') === 'true' || el.getAttribute('role') === 'textbox') score += 25;
    if (r.top > (window.innerHeight || 600) * 0.4) score += 15;
    inputScored.push({ el, r, score });
  }
  inputScored.sort((a, b) => b.score - a.score);
  if (inputScored.length) {
    bestInputRect = inputScored[0].r;
    const top = inputScored[0];
    for (const sp of buildSpecs(top.el, 'textbox')) {
      const cnt = sp.semanticCount || countMatches(sp.selector);
      if (cnt > 0) {
        out.input.push({
          key: 'input',
          selector: sp.selector,
          strategy: sp.strategy,
          score: Math.round(top.score + sp.bonus),
          reason: `Largest visible editable element (${Math.round(top.r.width)}x${Math.round(top.r.height)})`,
          match_count: cnt,
          visible: true,
        });
      }
    }
  }

  // 2. Send button candidates: nearest visible button to composer
  const btnNodes = Array.from(document.querySelectorAll("button, [role='button'], input[type='submit']"));
  const btnScored = [];
  for (const el of btnNodes) {
    if (!isVisible(el)) continue;
    const r = rectOf(el);
    const label = ((el.getAttribute('aria-label') || '') + ' ' + (el.innerText || el.textContent || '')).toLowerCase();
    if (/stop|cancel|abort/.test(label)) continue;
    let dist = 500;
    if (bestInputRect) {
      const dx = (r.left + r.width / 2) - (bestInputRect.left + bestInputRect.width / 2);
      const dy = (r.top + r.height / 2) - (bestInputRect.top + bestInputRect.height / 2);
      dist = Math.hypot(dx, dy);
    }
    let score = Math.max(0, 100 - dist / 10);
    if (/send|ask|submit/.test(label)) score += 45;
    if (el.type === 'submit') score += 20;
    btnScored.push({ el, r, dist, score });
  }
  btnScored.sort((a, b) => b.score - a.score);
  if (btnScored.length) {
    const top = btnScored[0];
    for (const sp of buildSpecs(top.el, 'button')) {
      const cnt = sp.semanticCount || countMatches(sp.selector);
      if (cnt > 0) {
        out.send_button.push({
          key: 'send_button',
          selector: sp.selector,
          strategy: sp.strategy,
          score: Math.round(top.score + sp.bonus),
          reason: `Nearest action button to composer (distance ${Math.round(top.dist)}px)`,
          match_count: cnt,
          visible: true,
        });
      }
    }
  }

  // 3. Response container candidates: last assistant/reply block
  const respNodes = Array.from(document.querySelectorAll(
    "[data-message-author-role='assistant'], [data-activeresponse], [class*='assistant'], [class*='response'], [class*='reply'], [class*='message']:not([class*='user']), article"
  ));
  const visibleResp = respNodes.filter((el) => isVisible(el) && (el.innerText || el.textContent || '').trim().length > 0);
  if (visibleResp.length) {
    const last = visibleResp[visibleResp.length - 1];
    for (const sp of buildSpecs(last, null)) {
      const cnt = sp.semanticCount || countMatches(sp.selector);
      if (cnt > 0) {
        out.response_container.push({
          key: 'response_container',
          selector: sp.selector,
          strategy: sp.strategy,
          score: 80 + sp.bonus,
          reason: 'Last visible assistant/message container with text',
          match_count: cnt,
          visible: true,
        });
      }
    }
  }

  // 4. Stop, Copy, New chat, Login candidates
  for (const el of document.querySelectorAll("button, a, [role='button'], [data-testid='profile'], [class*='avatar']")) {
    const label = ((el.getAttribute && el.getAttribute('aria-label')) || '') + ' ' + (el.innerText || el.textContent || '');
    const low = label.trim().toLowerCase();
    const href = (el.getAttribute && el.getAttribute('href')) || '';
    if (/stop|cancel generation|stop generating/.test(low)) {
      for (const sp of buildSpecs(el, 'button')) {
        const cnt = sp.semanticCount || countMatches(sp.selector);
        if (cnt > 0) out.stop_button.push({ key: 'stop_button', selector: sp.selector, strategy: sp.strategy, score: 70 + sp.bonus, reason: 'Stop control candidate', match_count: cnt, visible: isVisible(el) });
      }
    } else if (/copy/.test(low)) {
      for (const sp of buildSpecs(el, 'button')) {
        const cnt = sp.semanticCount || countMatches(sp.selector);
        if (cnt > 0) out.completion_indicator.push({ key: 'completion_indicator', selector: sp.selector, strategy: sp.strategy, score: 70 + sp.bonus, reason: 'Copy button candidate', match_count: cnt, visible: isVisible(el) });
      }
    } else if (/new chat|new conversation/.test(low) || href === '/new') {
      for (const sp of buildSpecs(el, el.tagName.toLowerCase() === 'a' ? 'link' : 'button')) {
        const cnt = sp.semanticCount || countMatches(sp.selector);
        if (cnt > 0) out.new_chat_button.push({ key: 'new_chat_button', selector: sp.selector, strategy: sp.strategy, score: 70 + sp.bonus, reason: 'New chat control candidate', match_count: cnt, visible: isVisible(el) });
      }
    } else if ((el.getAttribute && el.getAttribute('data-testid') === 'profile') || /avatar|account/.test((el.className || '') + ' ' + low)) {
      for (const sp of buildSpecs(el, null)) {
        const cnt = sp.semanticCount || countMatches(sp.selector);
        if (cnt > 0) out.login_indicator.push({ key: 'login_indicator', selector: sp.selector, strategy: sp.strategy, score: 65 + sp.bonus, reason: 'Profile/account indicator candidate', match_count: cnt, visible: isVisible(el) });
      }
    }
  }

  for (const key of Object.keys(out)) {
    const seen = new Set();
    out[key] = out[key]
      .sort((a, b) => b.score - a.score)
      .filter((c) => {
        if (seen.has(c.selector)) return false;
        seen.add(c.selector);
        return true;
      })
      .slice(0, 3);
  }
  return out;
}
"""


def _discover_from_html_bs4(html: str) -> Dict[str, List[SelectorCandidate]]:
    """Pure-Python BeautifulSoup fallback when live JS evaluation isn't available."""
    from bs4 import BeautifulSoup

    out: Dict[str, List[SelectorCandidate]] = {}
    if not html:
        return out
    soup = BeautifulSoup(html, "html.parser")

    def _spec_for(tag: Any, default_reason: str, key: str) -> List[SelectorCandidate]:
        cands: List[SelectorCandidate] = []
        tname = tag.name.lower()
        aria = tag.get("aria-label")
        testid = tag.get("data-testid")
        name = tag.get("name")
        tid = tag.get("id")
        classes = [c for c in (tag.get("class") or []) if c and c != "hidden"]
        if aria:
            cands.append(SelectorCandidate(key=key, selector=f"{tname}[aria-label='{aria}']", strategy="aria", score=95, reason=default_reason, match_count=1))
        if testid:
            cands.append(SelectorCandidate(key=key, selector=f"[data-testid='{testid}']", strategy="css", score=90, reason=default_reason, match_count=1))
        if name:
            cands.append(SelectorCandidate(key=key, selector=f"{tname}[name='{name}']", strategy="css", score=85, reason=default_reason, match_count=1))
        if tid:
            cands.append(SelectorCandidate(key=key, selector=f"#{tid}", strategy="css", score=80, reason=default_reason, match_count=1))
        if classes:
            cands.append(SelectorCandidate(key=key, selector=f"{tname}.{classes[0]}", strategy="css", score=70, reason=default_reason, match_count=len(soup.select(f"{tname}.{classes[0]}"))))
        cands.append(SelectorCandidate(key=key, selector=tname, strategy="css", score=50, reason=default_reason, match_count=len(soup.find_all(tname))))
        return cands[:3]

    inputs = soup.select("textarea, [contenteditable='true'], [role='textbox'], input[type='text'], input:not([type])")
    if inputs:
        out["input"] = _spec_for(inputs[0], "Editable input discovered from HTML", "input")

    buttons = [b for b in soup.select("button, [role='button'], input[type='submit']") if "stop" not in (b.get_text(" ", strip=True) + " " + (b.get("aria-label") or "")).lower()]
    if buttons:
        send_like = sorted(
            buttons,
            key=lambda b: (
                "send" in (b.get_text(" ", strip=True) + " " + (b.get("aria-label") or "")).lower(),
                b.get("type") == "submit",
            ),
            reverse=True,
        )
        out["send_button"] = _spec_for(send_like[0], "Send button candidate discovered from HTML", "send_button")

    replies = soup.select("[data-message-author-role='assistant'], [data-activeresponse], [class*='assistant'], [class*='reply'], [class*='response']")
    if replies:
        out["response_container"] = _spec_for(replies[-1], "Assistant reply container discovered from HTML", "response_container")

    return out


async def discover_selector_candidates(page: Any) -> Dict[str, List[SelectorCandidate]]:
    """Propose candidate selectors from the live DOM (with BS4 HTML fallback)."""
    eval_fn = getattr(page, "evaluate", None)
    if callable(eval_fn):
        try:
            raw = await eval_fn(_DISCOVER_CANDIDATES_JS)
            if isinstance(raw, dict):
                parsed: Dict[str, List[SelectorCandidate]] = {}
                for key, items in raw.items():
                    if isinstance(items, list) and items:
                        parsed[key] = [SelectorCandidate.model_validate(item) for item in items]
                if parsed:
                    return parsed
        except Exception:
            pass

    content_fn = getattr(page, "content", None)
    if callable(content_fn):
        try:
            html = await content_fn()
            return _discover_from_html_bs4(html or "")
        except Exception:
            pass
    return {}
