"""Provider configuration model + loading from the settings table.

The single source of truth is the ``summarizer.provider`` settings row (a
JSON-encoded string), seeded from ``contracts/summarizer-config.json``. Code
NEVER hardcodes provider-specific selectors — this module is the only place
that parses them, and every consumer receives a typed :class:`ProviderConfig`.

Loading rules:

1. Read the settings row via the repository (when available).
2. JSON-decode it and **deep-merge** over the defaults: a user who edits only
   ``url`` keeps every frozen default selector/timing key.
3. Corrupt/missing JSON degrades to the defaults (the frozen contract file
   when present, else the embedded seed) rather than crashing a run.

Also provides :func:`split_selector_list`, the top-level comma splitter used
everywhere a configured selector may carry comma-separated alternatives
(``"textarea, [contenteditable='true']"``).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, Field, ValidationError

from logging_config import get_logger

logger = get_logger("sidecar.summarizer.config")

# ---------------------------------------------------------------------------
# Defaults — byte-equivalent to contracts/summarizer-config.json
# ---------------------------------------------------------------------------

DEFAULT_PROVIDER_JSON = (
    '{"name":"user-custom-chat",'
    '"url":"https://user-ai-site.example.com",'
    '"selectors":{'
    '"input":"textarea, [contenteditable=\'true\']",'
    '"send_button":"button[type=\'submit\'], button[aria-label*=\'Send\']",'
    '"response_container":"[data-message-author-role=\'assistant\'], .assistant-message",'
    '"stop_button":"button[aria-label*=\'Stop\']",'
    '"completion_indicator":"[data-testid=\'copy-turn-action-button\'], button[aria-label*=\'Copy\']",'
    '"new_chat_button":"a[href=\'/new\'], button[aria-label*=\'New chat\']",'
    '"login_indicator":".user-avatar, [data-testid=\'profile\']",'
    '"limit_regions":"",'
    '"message_container":"[data-message-author-role=\'user\'], .user-message"},'
    '"timing":{'
    '"min_interval_seconds":20,'
    '"cooldown_calls":8,'
    '"cooldown_seconds":180,'
    '"daily_quota":40,'
    '"response_stability_polls":3,'
    '"stall_grace_seconds":40}}'
)


def _contract_defaults_path() -> Optional[Path]:
    """Locate ``contracts/summarizer-config.json`` (frozen-mode aware).

    Mirrors ``db.connection.get_schema_path``: PyInstaller bundles the
    contracts directory next to the exe under ``sys._MEIPASS``; source mode
    resolves two levels above this file.
    """
    if getattr(sys, "frozen", False):
        path = Path(getattr(sys, "_MEIPASS", "")) / "contracts" / "summarizer-config.json"
    else:
        path = Path(__file__).resolve().parents[2] / "contracts" / "summarizer-config.json"
    return path if path.is_file() else None


def default_provider_json() -> str:
    """The frozen default config as a JSON string.

    Prefers the real contract file; falls back to the embedded seed (which is
    kept byte-identical to it).
    """
    path = _contract_defaults_path()
    if path is not None:
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            pass
    return DEFAULT_PROVIDER_JSON


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class ProviderSelectors(BaseModel):
    """CSS/semantic selector lists (comma-separated alternatives) for one chat site."""

    input: str = "textarea, [contenteditable='true']"
    send_button: str = "button[type='submit'], button[aria-label*='Send']"
    response_container: str = "[data-message-author-role='assistant'], .assistant-message"
    stop_button: str = "button[aria-label*='Stop']"
    #: Rendered ONLY on a finished turn (copy/regenerate actions), scoped to
    #: the last response container. Stronger completion evidence than the
    #: still-generating indicator, which a hung stream can leave up forever.
    #: Optional: empty disables the probe.
    completion_indicator: str = (
        "[data-testid='copy-turn-action-button'], button[aria-label*='Copy']"
    )
    new_chat_button: str = "a[href='/new'], button[aria-label*='New chat']"
    login_indicator: str = ".user-avatar, [data-testid='profile']"
    #: Phase 2 optional anomaly/attachment selectors (empty = default heuristics).
    regenerate_button: str = ""
    quota_indicator: str = ""
    error_banner: str = ""
    attachment_indicator: str = ""
    #: Round 1 limit-detection scoping: where limit/cooldown banners may
    #: appear (toasts, alerts, role=alert/status, dialogs, banners). Empty
    #: uses the conservative defaults in ``summarizer.regions``.
    limit_regions: str = ""
    #: User + assistant message containers, ALWAYS excluded from every
    #: wall-text scan so pasted novel text can never trip a detector
    #: (the "slow down" quota false-alarm incident).
    message_container: str = "[data-message-author-role='user'], .user-message"

    def alternatives(self, key: str) -> List[str]:
        """Split one selector key into its top-level comma alternatives."""
        return split_selector_list(getattr(self, key))


class DetectionConfig(BaseModel):
    """Configurable login / quota / captcha detection rules for a ProviderProfile."""

    selectors: List[str] = Field(default_factory=list)
    text_markers: List[str] = Field(default_factory=list)
    logged_in_selectors: List[str] = Field(default_factory=list)
    #: Word-boundary patterns that SUPPRESS a matched marker (false-alarm
    #: escapes; also fed by the one-click "ignore this pattern" action).
    ignore_patterns: List[str] = Field(default_factory=list)
    cooldown_regex: str = (
        r"(?:try again|wait|available again)\s+(?:in\s+)?"
        r"(?:(\d+)\s*(?:h(?:ours?)?|hr?))?\s*"
        r"(?:(\d+)\s*(?:m(?:in(?:utes?)?)?))?\s*"
        r"(?:(\d+)\s*(?:s(?:ec(?:onds?)?)?))?"
    )


class ProviderTiming(BaseModel):
    """Timing knobs — the frozen keys of ``contracts/summarizer-config.json``.

    ``daily_quota`` accepts 0: the daily quota was REMOVED (the app is an
    unlimited-use case — :meth:`summarizer.guard.AntiAbuseGuard.check_daily_quota`
    is a no-op), and the Settings UI deliberately persists ``0`` as "no quota".
    A ``ge=1`` bound here made every saved-by-UI provider row unparsable,
    failing every job and ``GET /api/summarizer/limits``.
    """

    min_interval_seconds: int = Field(default=20, ge=0)
    cooldown_calls: int = Field(default=8, ge=1)
    cooldown_seconds: int = Field(default=180, ge=0)
    daily_quota: int = Field(default=40, ge=0)
    response_stability_polls: int = Field(default=3, ge=1)
    #: Seconds the response content must stay IDENTICAL while the site's
    #: "still generating" indicator is up before that indicator is treated as
    #: stale (hung stream / dropped final event). 0 disables the escape hatch.
    stall_grace_seconds: int = Field(default=40, ge=0, le=300)
    #: Phase 2 completion & cooldown knobs (optional, backwards-compatible).
    response_timeout_ms: int = Field(default=180_000, ge=1000)
    stability_poll_ms: int = Field(default=500, ge=50)
    stable_for_ms: int = Field(default=1500, ge=0)
    dom_quiet_ms: int = Field(default=1200, ge=0)
    max_cooldown_wait_seconds: int = Field(default=300, ge=0)


class ProviderConfig(BaseModel):
    """ProviderProfile abstraction: everything the engine needs to drive one AI chat site."""

    id: str = "custom"
    name: str = "user-custom-chat"
    url: str = "https://user-ai-site.example.com"
    note: str = "May need selector updates — sites change their DOM frequently."
    may_need_selector_updates: bool = True
    profile_dir: Optional[str] = None
    input_strategy: Literal["auto", "cdp_paste", "fill", "type"] = "auto"
    send_strategy: Literal["auto", "button_then_enter", "button_only", "enter_only"] = "auto"
    completion_strategy: Literal["auto", "combined", "observer", "stability"] = "auto"
    extraction_strategy: Literal["auto", "copy_then_dom", "dom_markdown", "dom_text"] = "auto"
    new_chat_strategy: Literal["auto", "button_then_goto", "goto_only"] = "auto"
    new_chat_every_n: int = Field(default=10, ge=1, le=10)
    reopen_on_browser_close: bool = True
    max_browser_relaunches: int = Field(default=3, ge=1, le=10)
    dismiss_selectors: List[str] = Field(default_factory=list)
    thinking_grace_seconds: float = Field(default=30.0, ge=5.0, le=300.0)
    stalled_timeout_seconds: float = Field(default=45.0, ge=5.0, le=300.0)
    remembered_input_strategy: Optional[
        Literal["cdp_paste", "fill", "type", "split_merge"]
    ] = None
    #: Round 1: treat a CONFIRMED limit banner as a run-level pause (the
    #: classic quota_exceeded behavior). When False, a confirmed banner only
    #: fails the current chapter attempt (retryable) instead of pausing the
    #: job — for sites whose banners are noisy/transient.
    treat_limit_as_fatal: bool = True
    login_detect: DetectionConfig = Field(default_factory=DetectionConfig)
    quota_detect: DetectionConfig = Field(default_factory=DetectionConfig)
    captcha_detect: DetectionConfig = Field(default_factory=DetectionConfig)
    selectors: ProviderSelectors = Field(default_factory=ProviderSelectors)
    timing: ProviderTiming = Field(default_factory=ProviderTiming)

    @property
    def limits_summary(self) -> str:
        # daily_quota is inert (the daily quota was removed for unlimited
        # use) — it is deliberately not part of the summary.
        return (
            f"{self.name} interval={self.timing.min_interval_seconds}s "
            f"cooldown={self.timing.cooldown_calls}ch/{self.timing.cooldown_seconds}s"
        )


#: Phase 2 public alias — ProviderConfig carries the full ProviderProfile schema.
ProviderProfile = ProviderConfig


# ---------------------------------------------------------------------------
# Loading / merging
# ---------------------------------------------------------------------------


def _deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge ``override`` into ``base`` (override wins, base keeps
    keys the user did not set)."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def parse_provider_config(raw_json: Optional[str]) -> ProviderConfig:
    """Parse a settings value into a ProviderConfig.

    ``None``/empty/corrupt JSON — and any row that fails validation (wrong
    value TYPE, out-of-range knob, ...) — yields the defaults: a broken
    settings row must never take the engine down (jobs, the limits endpoint
    and the doctor all load config on every call). The Settings UI writes
    valid JSON; this guards against hand-edited databases and older rows.
    """
    source: dict = {}
    if raw_json:
        try:
            decoded = json.loads(raw_json)
            if isinstance(decoded, dict):
                source = decoded
        except (ValueError, TypeError):
            source = {}
    defaults = json.loads(default_provider_json())
    merged = _deep_merge(defaults, source) if source else defaults
    try:
        return ProviderConfig.model_validate(merged)
    except ValidationError as exc:
        # Log to stderr (stdout is reserved for the handshake line) and
        # degrade to the defaults so a bad row can never block a run.
        logger.warning(
            "invalid summarizer.provider settings row — using defaults instead: %s",
            exc,
        )
        return ProviderConfig.model_validate(defaults)


def load_provider_config(repo=None, provider_id: Optional[str] = None) -> ProviderConfig:
    """Load the provider config from ``summarizer.provider`` or a named preset.

    When ``provider_id`` is given and differs from the currently active
    ``summarizer.provider`` setting, resolve it from the built-in + user
    presets in ``summarizer.providers`` so per-job provider overrides work
    without mutating global settings.

    ``repo`` may be ``None`` (tools run outside the sidecar process) — the
    defaults are used then.
    """
    raw: Optional[str] = None
    if repo is not None:
        try:
            setting = repo.get_setting("summarizer.provider")
        except Exception:
            setting = None  # unreadable DB → defaults
        if setting is not None:
            raw = setting.value
    cfg = parse_provider_config(raw)

    if provider_id and repo is not None and (
        cfg.id != provider_id and cfg.name.lower() != provider_id.lower()
    ):
        try:
            from summarizer.presets import find_preset, parse_user_presets, preset_config

            providers_row = repo.get_setting("summarizer.providers")
            user_presets = parse_user_presets(
                providers_row.value if providers_row is not None else None
            )
            preset = find_preset(provider_id, user_presets)
            if preset is not None:
                cfg = parse_provider_config(
                    json.dumps(preset_config(preset, include_profile=True))
                )
        except Exception:
            pass

    if repo is not None:
        try:
            every_n_row = repo.get_setting("summarizer.new_chat_every_n")
            if every_n_row is not None:
                val = json.loads(every_n_row.value)
                if not isinstance(val, bool) and isinstance(val, int) and 1 <= val <= 10:
                    cfg.new_chat_every_n = val
        except Exception:
            pass
    return cfg


def _slugify(value: str) -> str:
    slug = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in value.lower())
    parts = [p for p in slug.replace("_", "-").split("-") if p]
    return "-".join(parts)


def resolve_provider_id(
    repo: Any = None,
    cfg: Optional[ProviderConfig] = None,
    requested: Optional[str] = None,
) -> str:
    """Canonical provider-preset id for prompt-preset mapping lookups.

    The mapping table is keyed by provider *preset id* (``"gemini"``), but the
    engine historically derived the key three different ways — and the
    Settings form drops ``id`` from ``summarizer.provider`` on save, leaving
    ``cfg.id == "custom"``. Resolution order:

    1. an explicitly requested provider id (per-job override);
    2. ``cfg.id`` when it names a known preset (or is any non-``"custom"``
       explicit value when no preset registry is available);
    3. the ``summarizer.provider_id`` provenance row, when it names a known
       preset (survives the id-wiping Settings save on older installs);
    4. a unique name match: slug(preset name or id) == slug(cfg.name);
    5. ``"custom"``.
    """
    if requested and isinstance(requested, str) and requested.strip():
        return requested.strip()

    presets: list = []
    user_presets: list = []
    if repo is not None:
        try:
            from summarizer.presets import all_presets, parse_user_presets

            providers_row = repo.get_setting("summarizer.providers")
            user_presets = parse_user_presets(
                providers_row.value if providers_row is not None else None
            )
            presets = all_presets(user_presets)
        except Exception:
            presets, user_presets = [], []
    preset_ids = {str(p.get("id")) for p in presets if p.get("id")}

    cfg_id = getattr(cfg, "id", None) if cfg is not None else None
    if isinstance(cfg_id, str) and cfg_id.strip() and cfg_id.strip() != "custom":
        if not preset_ids or cfg_id.strip() in preset_ids:
            return cfg_id.strip()

    if repo is not None:
        try:
            row = repo.get_setting("summarizer.provider_id")
            if row is not None:
                decoded = json.loads(row.value)
                if (
                    isinstance(decoded, str)
                    and decoded.strip()
                    and decoded.strip() != "custom"
                    and (not preset_ids or decoded.strip() in preset_ids)
                ):
                    return decoded.strip()
        except Exception:
            pass

    if isinstance(cfg_id, str) and cfg_id.strip() and cfg_id.strip() != "custom":
        return cfg_id.strip()

    cfg_name = getattr(cfg, "name", None) if cfg is not None else None
    if presets and isinstance(cfg_name, str) and cfg_name.strip():
        target = _slugify(cfg_name)
        matches = [
            str(p["id"])
            for p in presets
            if p.get("id")
            and target in (_slugify(str(p["id"])), _slugify(str(p.get("name", ""))))
        ]
        if len(matches) == 1:
            return matches[0]

    return "custom"


# ---------------------------------------------------------------------------
# Selector-list splitting
# ---------------------------------------------------------------------------


def split_selector_list(raw: str) -> List[str]:
    """Split a configured selector value into individual CSS alternatives.

    Splits on top-level commas only — commas inside quotes, brackets or
    parens (e.g. ``[aria-label*='a,b']``) do not split. Empty/whitespace
    alternatives are dropped. A ``None``/empty input yields ``[]``.
    """
    if not raw or not raw.strip():
        return []
    parts: List[str] = []
    buf: List[str] = []
    depth = 0
    quote: Optional[str] = None
    for ch in raw:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
            buf.append(ch)
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            part = "".join(buf).strip()
            if part:
                parts.append(part)
            buf = []
            continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


# ---------------------------------------------------------------------------
# Parallel summarization (settings key owned by the batcher)
# ---------------------------------------------------------------------------

#: Settings key holding the parallel-tab count (JSON-encoded int). 1 = the
#: classic one-chat-at-a-time machine; N = N AI chat tabs run side by side.
PARALLEL_TABS_KEY = "summarizer.parallel_tabs"

#: Hard cap — the UI and the loader both clamp to this.
MAX_PARALLEL_TABS = 15

#: Defensive parse floor: a stored 0/negative must not spin up zero workers.
MIN_PARALLEL_TABS = 1


def ram_capped_parallel_tabs(requested: int) -> int:
    """Cap parallel tabs by available RAM (~750 MB/tab) to prevent pagefile thrashing."""
    try:
        import ctypes

        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            avail_mb = stat.ullAvailPhys // (1024 * 1024)
            ram_cap = max(1, int(avail_mb // 750))
            return min(requested, ram_cap)
    except Exception:
        pass
    return requested


def load_parallel_tabs(repo: Any = None) -> int:
    """Read ``summarizer.parallel_tabs`` (JSON int), clamped to 1..15.

    ``repo`` may be None (tools outside the sidecar) — the default 1 applies.
    A missing, corrupt, or out-of-range value degrades to the default instead
    of blocking a run; booleans are rejected (Python's ``bool`` subclasses
    ``int``, so the isinstance check is explicit).
    """
    if repo is None:
        return 1
    try:
        setting = repo.get_setting(PARALLEL_TABS_KEY)
    except Exception:
        return 1
    if setting is None:
        return 1
    try:
        value = json.loads(setting.value)
    except (ValueError, TypeError):
        return 1
    if isinstance(value, bool) or not isinstance(value, int):
        return 1
    return max(MIN_PARALLEL_TABS, min(MAX_PARALLEL_TABS, value))
