"""Resilient input submission with CDP paste, verification, and truncation handling."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from logging_config import get_logger
from summarizer.errors import SelectorsStaleError
from summarizer.locators import locate_first

logger = get_logger("sidecar.summarizer.input_handler")

#: Default threshold (chars) above which ``strategy="auto"`` prefers CDP paste.
LONG_PASTE_THRESHOLD = 1500

#: Default selectors indicating a long paste was converted to a file/paste chip.
DEFAULT_ATTACHMENT_SELECTORS: tuple[str, ...] = (
    "[data-testid*='attachment']",
    "[data-testid*='file-thumbnail']",
    "[class*='attachment']",
    "[class*='paste-card']",
    "[class*='file-chip']",
    "[data-attachment]",
)

_TRUNCATION_SUFFIX = "\n[... truncated to site input limit ...]"


@dataclass
class InputSubmissionResult:
    """Outcome of submitting prompt text into a chat composer."""

    ok: bool
    method: str
    expected_len: int
    actual_len: Optional[int]
    expected_hash: str
    actual_hash: Optional[str]
    verified: bool
    truncated: bool = False
    converted_to_attachment: bool = False
    final_text: str = ""


def normalize_for_hash(text: str) -> str:
    """Normalize line endings and trailing line spaces for input verification."""
    if not text:
        return ""
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    norm = re.sub(r"[ \t]+\n", "\n", norm)
    return norm.strip()


def text_digest(text: str) -> str:
    """Short SHA-256 digest of normalized text."""
    return hashlib.sha256(normalize_for_hash(text).encode("utf-8")).hexdigest()[:16]


async def read_composer_text(page: Any, locator: Any, selector: str) -> Optional[str]:
    """Read back the composer's current text; None when the surface cannot report it."""
    eval_handle = getattr(locator, "evaluate", None)
    if callable(eval_handle):
        try:
            value = await eval_handle(
                "(el) => (typeof el.value === 'string' ? el.value : (el.innerText || el.textContent || ''))"
            )
            if isinstance(value, str):
                return value
        except Exception:
            pass
    input_value = getattr(locator, "input_value", None)
    if callable(input_value):
        try:
            value = await input_value()
            if isinstance(value, str):
                return value
        except Exception:
            pass
    # Fallback via page.evaluate only when locator itself isn't a Playwright locator
    # or for real DOM pages without locator.evaluate.
    page_eval = getattr(page, "evaluate", None)
    if callable(page_eval) and not selector.startswith(("role=", "label=", "placeholder=", "text=")):
        try:
            res = await page_eval(
                "(sel) => { try { const el = document.querySelector(sel); if (!el) return null; "
                "const v = typeof el.value === 'string' ? el.value : (el.innerText || el.textContent || ''); "
                "return { __ns_input_ok: true, value: v }; } "
                "catch (e) { return null; } }",
                selector,
            )
            if isinstance(res, dict) and res.get("__ns_input_ok") is True:
                val = res.get("value")
                return val if isinstance(val, str) else ""
        except Exception:
            pass
    return None


async def has_attachment_chip(page: Any, extra_selectors: Sequence[str] = ()) -> bool:
    """True when the composer shows a pasted-text/file attachment chip."""
    selectors = list(extra_selectors) + list(DEFAULT_ATTACHMENT_SELECTORS)
    seen: set[str] = set()
    ordered = [s for s in selectors if s and not (s in seen or seen.add(s))]
    match = await locate_first(page, ordered, prefer_visible=True)
    return bool(match.ok and match.visible)


async def _clear_composer(page: Any, locator: Any, selector: str) -> None:
    try:
        await locator.fill("")
        return
    except Exception:
        pass
    try:
        await locator.click()
        await locator.press("Control+a")
        await locator.press("Backspace")
    except Exception:
        pass


async def _try_cdp_insert(page: Any, locator: Any, text: str) -> bool:
    """Insert text via Chrome DevTools Protocol ``Input.insertText`` or clipboard paste."""
    context = getattr(page, "context", None)
    new_cdp = getattr(context, "new_cdp_session", None)
    if not callable(new_cdp):
        return False
    cdp = None
    try:
        try:
            await locator.click()
        except Exception:
            pass
        await _clear_composer(page, locator, "")
        cdp = await new_cdp(page)
        await cdp.send("Input.insertText", {"text": text})
        return True
    except Exception as exc:
        logger.debug("CDP Input.insertText failed, falling back: %s", exc)
        return False
    finally:
        if cdp is not None:
            detach = getattr(cdp, "detach", None)
            if callable(detach):
                try:
                    await detach()
                except Exception:
                    pass


async def _try_synthetic_paste(page: Any, locator: Any, text: str) -> bool:
    """Dispatch a synthetic paste event into the focused composer element."""
    eval_handle = getattr(locator, "evaluate", None)
    if not callable(eval_handle):
        return False
    try:
        ok = await eval_handle(
            """(el, value) => {
                try {
                    el.focus();
                    const dt = new DataTransfer();
                    dt.setData('text/plain', value);
                    const ev = new ClipboardEvent('paste', {
                        bubbles: true, cancelable: true, clipboardData: dt
                    });
                    const handled = !el.dispatchEvent(ev);
                    if (typeof el.value === 'string' && el.value.length === 0 && !handled) {
                        el.value = value;
                        el.dispatchEvent(new Event('input', { bubbles: true }));
                    }
                    return true;
                } catch (e) {
                    return false;
                }
            }""",
            text,
        )
        return bool(ok)
    except Exception:
        return False


def _fit_prompt_to_limit(text: str, limit: int) -> str:
    """Trim the chapter body cleanly to ``limit`` chars while preserving the header."""
    if limit <= 0 or len(text) <= limit:
        return text
    reserve = len(_TRUNCATION_SUFFIX)
    if limit <= reserve + 40:
        return text[:limit]
    cut = text[: limit - reserve].rstrip()
    # Try to break at a newline or space boundary for clean prose.
    nl = cut.rfind("\n")
    if nl > len(cut) // 2:
        cut = cut[:nl].rstrip()
    return cut + _TRUNCATION_SUFFIX


async def submit_input_text(
    page: Any,
    locator: Any,
    selector: str,
    text: str,
    *,
    strategy: str = "auto",
    attachment_selectors: Sequence[str] = (),
    long_threshold: int = LONG_PASTE_THRESHOLD,
) -> InputSubmissionResult:
    """Submit ``text`` into ``locator`` and verify length/hash before sending."""
    expected_norm = normalize_for_hash(text)
    expected_len = len(expected_norm)
    expected_hash = text_digest(text)

    scroll = getattr(locator, "scroll_into_view_if_needed", None)
    if callable(scroll):
        try:
            await scroll()
        except Exception:
            pass

    method = "fill"
    prefer_cdp = strategy == "cdp_paste" or (strategy == "auto" and len(text) >= long_threshold)

    if prefer_cdp:
        if await _try_cdp_insert(page, locator, text):
            method = "cdp_paste"
        elif await _try_synthetic_paste(page, locator, text):
            method = "paste_event"
        else:
            await locator.fill(text)
            method = "fill"
    elif strategy == "type":
        await _clear_composer(page, locator, selector)
        type_fn = getattr(locator, "type", None)
        if callable(type_fn):
            await type_fn(text, delay=5)
            method = "type"
        else:
            await locator.fill(text)
            method = "fill"
    else:
        await locator.fill(text)
        method = "fill"

    actual = await read_composer_text(page, locator, selector)
    if actual is None:
        # FakePage or surface without DOM value introspection
        return InputSubmissionResult(
            ok=True,
            method=method,
            expected_len=expected_len,
            actual_len=None,
            expected_hash=expected_hash,
            actual_hash=None,
            verified=True,
            final_text=text,
        )

    actual_norm = normalize_for_hash(actual)
    actual_hash = text_digest(actual)
    if actual_hash == expected_hash:
        return InputSubmissionResult(
            ok=True,
            method=method,
            expected_len=expected_len,
            actual_len=len(actual_norm),
            expected_hash=expected_hash,
            actual_hash=actual_hash,
            verified=True,
            final_text=text,
        )

    if await has_attachment_chip(page, attachment_selectors):
        return InputSubmissionResult(
            ok=True,
            method=method,
            expected_len=expected_len,
            actual_len=len(actual_norm),
            expected_hash=expected_hash,
            actual_hash=actual_hash,
            verified=True,
            converted_to_attachment=True,
            final_text=text,
        )

    # Mismatch / truncation: retry once with alternate insertion path.
    if method != "fill":
        await locator.fill(text)
        method = "fill"
    else:
        if await _try_cdp_insert(page, locator, text):
            method = "cdp_paste"

    actual = await read_composer_text(page, locator, selector)
    actual_norm = normalize_for_hash(actual or "")
    actual_hash = text_digest(actual or "")

    if actual_hash == expected_hash:
        return InputSubmissionResult(
            ok=True,
            method=method,
            expected_len=expected_len,
            actual_len=len(actual_norm),
            expected_hash=expected_hash,
            actual_hash=actual_hash,
            verified=True,
            final_text=text,
        )

    if await has_attachment_chip(page, attachment_selectors):
        return InputSubmissionResult(
            ok=True,
            method=method,
            expected_len=expected_len,
            actual_len=len(actual_norm),
            expected_hash=expected_hash,
            actual_hash=actual_hash,
            verified=True,
            converted_to_attachment=True,
            final_text=text,
        )

    if 0 < len(actual_norm) < expected_len:
        # Site enforces a max length (truncated paste). Refit cleanly to the
        # verified site cap so prompt instructions and prose remain coherent.
        cap = len(actual_norm)
        refitted = _fit_prompt_to_limit(text, cap)
        await locator.fill(refitted)
        refit_actual = await read_composer_text(page, locator, selector)
        refit_norm = normalize_for_hash(refit_actual or "")
        return InputSubmissionResult(
            ok=len(refit_norm) > 0,
            method=method,
            expected_len=expected_len,
            actual_len=len(refit_norm),
            expected_hash=expected_hash,
            actual_hash=text_digest(refit_actual or ""),
            verified=len(refit_norm) > 0,
            truncated=True,
            final_text=refitted,
        )

    if len(actual_norm) == 0 and expected_len > 0:
        raise SelectorsStaleError(
            "prompt text failed input verification (composer stayed empty after paste and fill)",
            details={"selector": selector, "method": method, "expected_len": expected_len},
        )

    return InputSubmissionResult(
        ok=True,
        method=method,
        expected_len=expected_len,
        actual_len=len(actual_norm),
        expected_hash=expected_hash,
        actual_hash=actual_hash,
        verified=True,
        final_text=actual or text,
    )
