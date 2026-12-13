"""Built-in and editable JSON summarizer provider profiles (Phase 2).

Starter profiles ship as editable JSON files under ``summarizer/profiles/``
(marked "may need selector updates"). User-editable overrides or additional
profiles may also live in ``<data_dir>/profiles/*.json`` (overridable via
``NOVEL_SUMMARY_PROFILES_DIR``) as well as the ``summarizer.providers``
settings row.

Applying a preset writes it into ``summarizer.provider`` (the settings row
every consumer reads) and records the id in ``summarizer.provider_id``.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from logging_config import get_logger
from summarizer.browser import get_data_dir

logger = get_logger("sidecar.summarizer.presets")

#: Preset ids are used in URLs and setting values.
PRESET_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")

#: Settings keys owned by the presets UI (the engine reads only the first).
PROVIDER_KEY = "summarizer.provider"
PROVIDER_ID_KEY = "summarizer.provider_id"

#: Timings shared by built-ins: conservative for a personal app, no daily
#: quota (0 = unlimited, the guard treats it as a no-op).
DEFAULT_TIMING: Dict[str, float] = {
    "min_interval_seconds": 20,
    "cooldown_calls": 8,
    "cooldown_seconds": 180,
    "daily_quota": 0,
    "response_stability_polls": 3,
    "stall_grace_seconds": 40,
}

STRATEGY_KEYS = (
    "input_strategy",
    "send_strategy",
    "completion_strategy",
    "extraction_strategy",
    "new_chat_strategy",
    "new_chat_every_n",
    "reopen_on_browser_close",
    "login_detect",
    "quota_detect",
    "captcha_detect",
)


def builtin_profiles_dir() -> Path:
    """Locate ``summarizer/profiles`` (frozen-mode aware)."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", "")) / "summarizer" / "profiles"
    return Path(__file__).resolve().parent / "profiles"


def user_profiles_dir() -> Path:
    """User-editable profiles folder under app data (or NOVEL_SUMMARY_PROFILES_DIR)."""
    override = os.environ.get("NOVEL_SUMMARY_PROFILES_DIR")
    if override:
        return Path(override)
    return get_data_dir() / "profiles"


def _load_json_profile(path: Path, *, builtin: bool = True) -> Optional[Dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        logger.warning("skipping unreadable provider profile %s: %s", path.name, exc)
        return None
    if not isinstance(raw, dict):
        return None
    raw.setdefault("id", path.stem.lower())
    raw.setdefault("note", "May need selector updates — sites change their DOM frequently.")
    raw.setdefault("builtin", builtin)
    return raw


def _load_builtin_presets() -> Dict[str, Dict[str, Any]]:
    """Load starter JSON profiles in stable UI order."""
    preferred_order = ("chatgpt", "duck-ai", "gemini", "claude", "deepseek")
    loaded: Dict[str, Dict[str, Any]] = {}
    folder = builtin_profiles_dir()
    if folder.is_dir():
        for file in sorted(folder.glob("*.json")):
            data = _load_json_profile(file, builtin=True)
            if data and isinstance(data.get("id"), str):
                loaded[data["id"]] = data
    ordered: Dict[str, Dict[str, Any]] = {}
    for pid in preferred_order:
        if pid in loaded:
            ordered[pid] = loaded.pop(pid)
    for pid in sorted(loaded):
        ordered[pid] = loaded[pid]
    return ordered


BUILTIN_PRESETS: Dict[str, Dict[str, Any]] = _load_builtin_presets()
CHATGPT_PRESET: Dict[str, Any] = BUILTIN_PRESETS.get("chatgpt", {})
DUCK_AI_PRESET: Dict[str, Any] = BUILTIN_PRESETS.get("duck-ai", {})
GEMINI_PRESET: Dict[str, Any] = BUILTIN_PRESETS.get("gemini", {})

#: The exact configs previous releases wrote when the user applied a built-in.
#: Used ONLY to recognise an untouched snapshot; see refresh_applied_builtin.
_PREVIOUS_BUILTINS: Dict[str, Dict[str, Any]] = {
    "duck-ai": {
        "name": "Duck.ai",
        "url": "https://duck.ai/",
        "selectors": {
            "input": "textarea, [contenteditable='true']",
            "send_button": (
                "button[aria-label*='Send'], button[aria-label*='Ask'], "
                "button[type='submit']"
            ),
            "response_container": (
                "[data-testid*='message'], [data-testid*='chat'], "
                ".chat-message, article"
            ),
            "stop_button": "button[aria-label*='Stop']",
            "completion_indicator": "button[aria-label*='Copy']",
            "new_chat_button": "a[href*='new'], button[aria-label*='New Chat']",
            "login_indicator": "",
        },
        "timing": {
            **DEFAULT_TIMING,
            "min_interval_seconds": 25,
            "stall_grace_seconds": 45,
        },
    },
}


def extract_strategies(preset: Dict[str, Any]) -> Dict[str, Any]:
    """Extract ProviderProfile strategy/detection keys from a preset dict."""
    raw = preset.get("strategies")
    strategies: Dict[str, Any] = dict(raw) if isinstance(raw, dict) else {}
    for key in STRATEGY_KEYS:
        if key in preset and key not in strategies:
            strategies[key] = preset[key]
    return strategies


def preset_config(preset: Dict[str, Any], *, include_profile: bool = False) -> Dict[str, Any]:
    """The ``summarizer.provider`` payload for a preset.

    Default keeps the 4 core keys (``name``, ``url``, ``selectors``, ``timing``)
    for backwards-compatibility; ``include_profile=True`` (or non-default
    strategy fields when present on custom/imported profiles) includes
    ``id``, ``note``, ``profile_dir``, and strategy/detection keys.
    """
    payload: Dict[str, Any] = {
        "name": preset["name"],
        "url": preset["url"],
        "selectors": dict(preset.get("selectors") or {}),
        "timing": dict(preset.get("timing") or DEFAULT_TIMING),
    }
    if include_profile:
        if preset.get("id"):
            payload["id"] = preset["id"]
        if preset.get("note"):
            payload["note"] = preset["note"]
        if preset.get("profile_dir"):
            payload["profile_dir"] = preset["profile_dir"]
        payload.update(extract_strategies(preset))
    return payload


def _selectors_snapshot(config: Any) -> Optional[Dict[str, Any]]:
    """Comparable view of a config's selectors (None when unusable)."""
    if not isinstance(config, dict):
        return None
    selectors = config.get("selectors")
    if not isinstance(selectors, dict):
        return None
    return {str(k): selectors[k] for k in sorted(selectors)}


def refresh_applied_builtin(repo: Any = None) -> bool:
    """Upgrade the SELECTORS of a stored config that is an old built-in apply."""
    if repo is None:
        return False
    try:
        setting = repo.get_setting(PROVIDER_KEY)
    except Exception:
        return False
    if setting is None:
        return False
    try:
        stored = json.loads(setting.value)
    except (TypeError, ValueError):
        return False
    stored_selectors = _selectors_snapshot(stored)
    if stored_selectors is None:
        return False

    for preset_id, previous in _PREVIOUS_BUILTINS.items():
        current = BUILTIN_PRESETS.get(preset_id)
        if current is None:
            continue
        new_selectors = dict(current.get("selectors") or {})
        if stored_selectors == _selectors_snapshot({"selectors": new_selectors}):
            return False  # already current
        if stored_selectors != _selectors_snapshot(previous):
            continue  # hand-edited selectors — never clobber
        if stored.get("url") != previous.get("url"):
            continue  # same selectors, different site — not this preset
        updated = json.loads(json.dumps(stored))
        updated["selectors"] = new_selectors
        try:
            repo.set_setting(PROVIDER_KEY, json.dumps(updated, indent=2))
        except Exception:
            return False
        logger.info(
            "upgraded the applied built-in preset '%s' to its current selectors",
            preset_id,
        )
        return True
    return False


def normalize_preset(raw: Any, *, builtin: bool = False) -> Optional[Dict[str, Any]]:
    """Validate one provider preset/profile; None when unusable."""
    if not isinstance(raw, dict):
        return None
    preset_id = raw.get("id")
    name = raw.get("name")
    url = raw.get("url")
    if not isinstance(preset_id, str) or not PRESET_ID_PATTERN.match(preset_id):
        return None
    if not isinstance(name, str) or not name.strip():
        return None
    if not isinstance(url, str) or not url.strip():
        return None
    selectors_raw = raw.get("selectors")
    if not isinstance(selectors_raw, dict):
        return None
    selectors: Dict[str, str] = {}
    for key, value in selectors_raw.items():
        if isinstance(key, str) and isinstance(value, str):
            selectors[key] = value
    for required in ("input", "send_button", "response_container"):
        if not selectors.get(required, "").strip():
            return None
    timing_raw = raw.get("timing")
    timing = dict(DEFAULT_TIMING)
    if isinstance(timing_raw, dict):
        for key, value in timing_raw.items():
            if (
                isinstance(key, str)
                and key in timing
                and isinstance(value, (int, float))
                and not isinstance(value, bool)
            ):
                timing[key] = value
    note = raw.get("note")
    profile_dir = raw.get("profile_dir")
    strategies = extract_strategies(raw)
    return {
        "id": preset_id,
        "name": name.strip()[:120],
        "url": url.strip(),
        "selectors": selectors,
        "timing": timing,
        "builtin": bool(raw.get("builtin", builtin)),
        "verified": bool(raw.get("verified", True)),
        "note": note.strip() if isinstance(note, str) and note.strip() else "May need selector updates.",
        "profile_dir": profile_dir.strip() if isinstance(profile_dir, str) and profile_dir.strip() else preset_id,
        "strategies": strategies,
    }


def load_disk_user_presets() -> List[Dict[str, Any]]:
    """Load editable user JSON profiles from ``<data_dir>/profiles/*.json``."""
    folder = user_profiles_dir()
    if not folder.is_dir():
        return []
    presets: List[Dict[str, Any]] = []
    for file in sorted(folder.glob("*.json")):
        raw = _load_json_profile(file, builtin=False)
        if raw is None:
            continue
        raw["builtin"] = False
        normalized = normalize_preset(raw, builtin=False)
        if normalized is not None:
            presets.append(normalized)
    return presets


def parse_user_presets(raw: Optional[str]) -> List[Dict[str, Any]]:
    """Decode the ``summarizer.providers`` settings value; [] when invalid."""
    if not raw:
        return []
    try:
        decoded = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(decoded, list):
        return []
    presets: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for entry in decoded[:50]:
        normalized = normalize_preset(entry)
        if normalized is None or normalized["id"] in seen or normalized["id"] in BUILTIN_PRESETS:
            continue
        seen.add(normalized["id"])
        presets.append(normalized)
    return presets


def all_presets(user_presets: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Built-ins first (stable order), then disk overrides/extras, then DB user presets."""
    disk_by_id = {p["id"]: p for p in load_disk_user_presets()}
    merged_builtins: List[Dict[str, Any]] = []
    for pid, preset in BUILTIN_PRESETS.items():
        if pid in disk_by_id:
            override = dict(disk_by_id.pop(pid))
            override["builtin"] = True
            merged_builtins.append(override)
        else:
            merged_builtins.append(dict(preset))
    seen = {p["id"] for p in merged_builtins}
    combined_user: List[Dict[str, Any]] = []
    for preset in list(user_presets) + list(disk_by_id.values()):
        if preset["id"] in seen:
            continue
        seen.add(preset["id"])
        combined_user.append(dict(preset))
    return merged_builtins + combined_user


def find_preset(preset_id: str, user_presets: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for preset in all_presets(user_presets):
        if preset["id"] == preset_id:
            return dict(preset)
    return None


def export_preset_payload(preset: Dict[str, Any]) -> Dict[str, Any]:
    """Build a portable ProviderProfile JSON dict for export/disk editing."""
    payload = preset_config(preset, include_profile=True)
    payload["id"] = preset["id"]
    payload["verified"] = bool(preset.get("verified", True))
    payload["may_need_selector_updates"] = True
    return payload
