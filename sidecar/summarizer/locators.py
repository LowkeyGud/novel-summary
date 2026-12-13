"""Resilient locator resolution over Playwright and FakePage surfaces.

Supports ordered fallback lists combining semantic Playwright locators
(``role=...``, ``label=...``, ``placeholder=...``, ``text=...``) and standard
CSS/Playwright selectors, preferring semantic/aria locators when configured.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, List, Optional, Sequence

_ROLE_RE = re.compile(
    r"^role=([a-zA-Z0-9_-]+)(?:\[\s*name\s*=\s*(['\"])(.*?)\2(?:\s*,\s*exact\s*=\s*(true|false))?\s*\])?$"
)
_PREFIX_RE = re.compile(r"^(label|placeholder|text)=(.+)$", re.IGNORECASE)


@dataclass
class LocatorMatch:
    """Outcome of trying ordered selector alternatives against a page."""

    key: str
    raw: str
    alternatives: List[str]
    matched: Optional[str] = None
    locator: Any = None
    count: int = 0
    visible: bool = False

    @property
    def ok(self) -> bool:
        return self.matched is not None


def is_css_selector(spec: str) -> bool:
    """True when ``spec`` is safe for ``document.querySelectorAll`` in JS.

    Playwright-only engines (``role=``, ``text=``, ``label=``, ``placeholder=``,
    ``:has-text(``, ``>>``) throw ``DOMException`` in ``querySelectorAll`` and
    must be probed via Playwright locators on the Python side instead.
    """
    stripped = (spec or "").strip()
    if not stripped:
        return False
    lowered = stripped.lower()
    if lowered.startswith(("role=", "text=", "label=", "placeholder=", "xpath=", "css=")):
        return False
    if ":has-text(" in lowered or ":text(" in lowered or " >> " in stripped:
        return False
    return True


def css_only_alternatives(alternatives: Sequence[str]) -> List[str]:
    """Filter alternatives down to pure CSS selectors safe for DOM querySelectorAll."""
    return [sel for sel in alternatives if is_css_selector(sel)]


def resolve_locator(page: Any, selector_spec: str) -> Any:
    """Resolve one selector specification into a Playwright Locator.

    Supports:
    - ``role=button[name="Send"]`` -> ``page.get_by_role("button", name="Send")``
    - ``label=Message input`` -> ``page.get_by_label("Message input")``
    - ``placeholder=Ask anything`` -> ``page.get_by_placeholder("Ask anything")``
    - ``text=New chat`` -> ``page.get_by_text("New chat")``
    - Any standard CSS or Playwright selector -> ``page.locator(selector_spec)``
    """
    spec = (selector_spec or "").strip()
    role_match = _ROLE_RE.match(spec)
    if role_match:
        role = role_match.group(1)
        name = role_match.group(3)
        exact_raw = role_match.group(4)
        get_by_role = getattr(page, "get_by_role", None)
        if callable(get_by_role):
            kwargs: dict[str, Any] = {}
            if name is not None:
                kwargs["name"] = name
            if exact_raw is not None:
                kwargs["exact"] = exact_raw.lower() == "true"
            return get_by_role(role, **kwargs)
        # Fallback for fake/mock pages without get_by_role
        if name is not None:
            escaped = name.replace("'", "\\'")
            return page.locator(f"[role='{role}'][aria-label*='{escaped}']")
        return page.locator(f"[role='{role}']")

    pref_match = _PREFIX_RE.match(spec)
    if pref_match:
        kind = pref_match.group(1).lower()
        value = pref_match.group(2).strip()
        if (value.startswith('"') and value.endswith('"')) or (
            value.startswith("'") and value.endswith("'")
        ):
            value = value[1:-1]
        if kind == "label":
            fn = getattr(page, "get_by_label", None)
            if callable(fn):
                return fn(value)
            return page.locator(f"[aria-label*='{value}']")
        if kind == "placeholder":
            fn = getattr(page, "get_by_placeholder", None)
            if callable(fn):
                return fn(value)
            return page.locator(f"[placeholder*='{value}']")
        if kind == "text":
            fn = getattr(page, "get_by_text", None)
            if callable(fn):
                return fn(value)
            return page.locator(f":has-text('{value}')")

    return page.locator(spec)


async def is_locator_visible(locator: Any) -> bool:
    """Best-effort visibility check on the first matched element."""
    try:
        return bool(await locator.first.is_visible())
    except Exception:
        return False


async def locate_first(
    page: Any,
    alternatives: Sequence[str],
    *,
    key: str = "",
    raw: str = "",
    prefer_visible: bool = False,
) -> LocatorMatch:
    """Try ordered selector alternatives; return the first match."""
    alts = [a for a in alternatives if a and a.strip()]
    result = LocatorMatch(key=key, raw=raw or ", ".join(alts), alternatives=alts)
    fallback: Optional[dict[str, Any]] = None

    for selector in alts:
        try:
            locator = resolve_locator(page, selector)
            count = int(await locator.count())
        except Exception:
            continue
        if count <= 0:
            continue
        visible = await is_locator_visible(locator)
        if not prefer_visible or visible:
            result.matched = selector
            result.locator = locator
            result.count = count
            result.visible = visible
            return result
        if fallback is None:
            fallback = {"selector": selector, "locator": locator, "count": count}

    if fallback is not None:
        result.matched = fallback["selector"]
        result.locator = fallback["locator"]
        result.count = fallback["count"]
        result.visible = False
    return result
