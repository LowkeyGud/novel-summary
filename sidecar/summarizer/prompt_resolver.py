"""Single prompt-preset resolution chain (provider > global > default).

Replaces the three divergent resolvers that used to disagree: the job
snapshot builder (``jobs/snapshot.py``), ``GET /api/prompts/resolve``
(``routers/presets.py``) and the batcher's quality loader
(``summarizer/quality_context.py``). Every consumer now resolves through
:func:`resolve_prompt` so the preset Settings *shows* is the preset the
summarizer *sends*.

Settings is the ONLY control surface (owner decision): the per-provider
mapping picked in Settings → Providers wins. Per-novel presets
(``novels.prompt_preset`` / ``novels.default_preset_id``) and per-job preset
ids were removed because stale stored values silently shadowed the
provider assignment. What remains, highest first:

1. **explicit text** — a verbatim custom prompt handed to the resolver by
   an API caller (no UI writes one today);
2. **provider** — the per-provider mapping in
   ``provider_preset_mappings``, keyed by canonical provider preset id
   (see ``summarizer.config.resolve_provider_id``);
3. **global** — legacy settings rows ``summarizer.prompt_template`` +
   ``summarizer.custom_prompt`` (dormant fallback below the provider);
4. **default** — the built-in default, honoring a user-edited ``default``
   prompt-preset row when its template differs from stock.

``"default"`` / ``"custom"`` / legacy aliases that collapse to ``"default"``
never *block* resolution — they mean "no explicit choice", not a choice.
A resolved *database* preset carries its template text verbatim; a legacy
template name carries none (caller renders legacy paths). Resolution never
raises: unreadable DBs/settings degrade to the next stage.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Optional

from logging_config import get_logger
from summarizer.prompt_presets import (
    DEFAULT_PRESET,
    DEFAULT_PROMPT_TEXT,
    LEGACY_TEMPLATE_ALIASES,
    normalize_preset_id,
)
from summarizer.prompts import template_names

logger = get_logger("sidecar.summarizer.prompt_resolver")


@dataclass(frozen=True)
class ResolvedPrompt:
    """Outcome of :func:`resolve_prompt`.

    ``preset_id`` is a DB prompt-preset id (``custom_…`` / ``"default"``), a
    legacy template name, ``"custom"`` for a template-only resolution, or
    ``None`` when nothing matched (source ``"default"``). ``template`` is the
    verbatim prompt text for DB/custom resolutions, else ``None``.
    """

    preset_id: Optional[str]
    template: Optional[str]
    source: str  # job (explicit text) | provider | global | default


_NONE = ResolvedPrompt(None, None, "default")


def lookup_preset(db_path: Any, preset_id: Optional[str]) -> Optional[dict]:
    """Return ``{id, template, default_language, default_length}`` or None."""
    if not preset_id or not db_path:
        return None
    try:
        from db.connection import connect

        with connect(db_path) as conn:
            row = conn.execute(
                "SELECT id, template, default_language, default_length "
                "FROM prompt_presets WHERE id = ?",
                (preset_id,),
            ).fetchone()
            if row is not None:
                return dict(row)
    except Exception:
        logger.debug("prompt preset lookup failed for %r", preset_id, exc_info=True)
        return None
    return None


def lookup_provider_mapping(db_path: Any, provider_id: Optional[str]) -> Optional[dict]:
    """Return ``{preset_id, template}`` for a provider mapping, or None.

    Logs (never raises) when the mapping points at a missing/empty preset so
    a silently-ignored provider assignment is diagnosable from job logs.
    """
    if not provider_id or not db_path:
        return None
    try:
        from db.connection import connect

        with connect(db_path) as conn:
            mapping = conn.execute(
                "SELECT preset_id FROM provider_preset_mappings WHERE provider_id = ?",
                (provider_id,),
            ).fetchone()
            if mapping is None or not mapping["preset_id"]:
                return None
            row = conn.execute(
                "SELECT template FROM prompt_presets WHERE id = ?",
                (mapping["preset_id"],),
            ).fetchone()
            template = (row["template"] or "").strip() if row else ""
            if not template:
                logger.warning(
                    "provider %r is mapped to prompt preset %r, which is missing "
                    "or empty — falling back to the next preset source",
                    provider_id,
                    mapping["preset_id"],
                )
                return None
            return {"preset_id": mapping["preset_id"], "template": row["template"]}
    except Exception:
        logger.warning(
            "provider prompt mapping lookup failed for %r", provider_id, exc_info=True
        )
        return None


def _json_setting(repo: Any, key: str) -> Any:
    """JSON-decode a settings row (values are JSON-encoded strings)."""
    try:
        raw = repo.get_setting(key)
    except Exception:
        return None
    if raw is None:
        return None
    value = getattr(raw, "value", raw)
    try:
        return json.loads(value)
    except Exception:
        return None


def _classify(db_path: Any, preset_id: Optional[str]) -> Optional[ResolvedPrompt]:
    """Classify one candidate id; source is filled in by the caller stage.

    ``"default"``, ``"custom"`` and legacy aliases collapsing to
    ``"default"`` classify as *no choice* (None) so they can never shadow
    the provider mapping — the builtin default is handled at the default
    stage, where a user-edited builtin row is honored.
    """
    if not preset_id or not isinstance(preset_id, str):
        return None
    pid = preset_id.strip()
    if not pid or pid == "auto" or pid == "custom" or pid == DEFAULT_PRESET:
        return None
    row = lookup_preset(db_path, pid)
    if row is not None:
        template = (row.get("template") or "").strip()
        if template:
            return ResolvedPrompt(pid, row.get("template"), "")
        logger.warning("prompt preset %r has an empty template — skipping", pid)
        return None
    # Real legacy template names (detailed_prose, bullet_points, …) keep
    # their historical rendering; pure aliases that only collapse to the
    # builtin default (brief, standard, …) mean "no choice" and skip.
    if pid in template_names():
        return ResolvedPrompt(pid, None, "")
    if pid in LEGACY_TEMPLATE_ALIASES:
        return None
    if _is_legacy_alias(pid):
        return ResolvedPrompt(pid, None, "")
    logger.debug("unknown prompt preset id %r — skipping", pid)
    return None


def _is_legacy_alias(pid: str) -> bool:
    try:
        normalize_preset_id(pid)
        return True
    except Exception:
        return False


def _stage(db_path: Any, preset_id: Optional[str], source: str) -> Optional[ResolvedPrompt]:
    resolved = _classify(db_path, preset_id)
    if resolved is None:
        return None
    return ResolvedPrompt(resolved.preset_id, resolved.template, source)


def _default_stage(db_path: Any) -> ResolvedPrompt:
    """Built-in default, honoring a user-edited builtin row when customized."""
    row = lookup_preset(db_path, DEFAULT_PRESET)
    if row is not None:
        template = (row.get("template") or "").strip()
        if template and template != DEFAULT_PROMPT_TEXT.strip():
            return ResolvedPrompt(DEFAULT_PRESET, row.get("template"), "default")
    return _NONE


def resolve_prompt(
    repo: Any,
    *,
    provider_id: Optional[str] = None,
    explicit_custom_prompt: Optional[str] = None,
) -> ResolvedPrompt:
    """Resolve the effective prompt preset; see module docstring for order.

    ``provider_id`` defaults to the canonical active provider when omitted
    (diagnostic callers such as ``GET /api/prompts/resolve``).
    """
    db_path = getattr(repo, "db_path", "") if repo is not None else ""

    # 1. Explicit verbatim text from an API caller (no UI writer).
    custom = explicit_custom_prompt.strip() if isinstance(explicit_custom_prompt, str) else ""
    if custom:
        return ResolvedPrompt("custom", explicit_custom_prompt, "job")

    # 2. Per-provider mapping (Settings → Providers → Prompt preset) — the
    #    single control surface.
    effective_provider = provider_id
    if not effective_provider and repo is not None:
        try:
            from summarizer.config import load_provider_config, resolve_provider_id

            effective_provider = resolve_provider_id(repo, load_provider_config(repo))
        except Exception:
            effective_provider = None
    mapping = lookup_provider_mapping(db_path, effective_provider)
    if mapping is not None:
        if mapping["preset_id"] == DEFAULT_PRESET:
            # Explicitly mapped to the builtin default: honor it directly
            # (edited builtin row or stock rendering), skip legacy globals.
            return _default_stage(db_path)
        return ResolvedPrompt(mapping["preset_id"], mapping["template"], "provider")

    # 3. Legacy globals (settings rows; dormant fallback).
    if repo is not None:
        g_template = _json_setting(repo, "summarizer.prompt_template")
        g_custom_raw = _json_setting(repo, "summarizer.custom_prompt")
        g_custom = g_custom_raw.strip() if isinstance(g_custom_raw, str) else ""
        if isinstance(g_template, str) and g_template.strip() and g_template.strip() != "custom":
            resolved = _stage(db_path, g_template, "global")
            if resolved is not None:
                return resolved
        if g_custom:
            pid = g_template.strip() if isinstance(g_template, str) and g_template.strip() else "custom"
            return ResolvedPrompt(pid, g_custom_raw, "global")
        if isinstance(g_template, str) and g_template.strip() == "custom":
            return ResolvedPrompt("custom", None, "global")

    # 4. Built-in default.
    return _default_stage(db_path)
