"""Immutable per-job configuration snapshot (JobConfigSnapshot)."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Optional

from contracts.entities import (
    CreateJobRequest,
    Job,
    JobConfigSnapshot,
    ProviderLaneAllocation,
)
from db.repository import Repository
from summarizer.config import load_provider_config
from summarizer.prompts import DEFAULT_TEMPLATE, build_prompt


def _read_json_setting(repo: Repository, key: str, default: Any = None) -> Any:
    raw = repo.get_setting(key)
    if raw is None:
        return default
    # ``Repository.get_setting`` returns a ``Setting`` model; tolerate plain
    # strings too (fakes/older callers) by reading ``.value`` when present.
    value = getattr(raw, "value", raw)
    try:
        return json.loads(value)
    except Exception:
        return default


def _sha256_short(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _lookup_custom_preset(db_path: str, preset_id: Optional[str]) -> Optional[dict]:
    """Return ``{id, template, default_language, default_length}`` from prompt_presets, or None."""
    from summarizer.prompt_resolver import lookup_preset

    return lookup_preset(db_path, preset_id)


def resolve_job_snapshot(
    repo: Repository,
    req: Optional[CreateJobRequest] = None,
    *,
    novel_id: Optional[int] = None,
    backfilled: bool = False,
) -> JobConfigSnapshot:
    """Resolve provider > global > default into a JobConfigSnapshot.

    Settings is the only prompt-preset control surface (per-provider mapping
    in Settings → Providers); per-novel and per-job preset ids are ignored.
    Resolution itself lives in ``summarizer.prompt_resolver`` (shared with
    ``GET /api/prompts/resolve`` and the batcher). The resolved DB preset id
    (e.g. ``custom_…``) is stored in ``preset_id`` and its template text in
    ``custom_prompt`` so the snapshot stays immutable and self-contained.
    """
    from summarizer.config import resolve_provider_id
    from summarizer.prompt_resolver import resolve_prompt

    nid = req.novel_id if req is not None else novel_id
    novel = repo.get_novel(nid) if nid is not None else None

    # 1. Providers + total lanes. Multi-provider mode (req.provider_ids)
    #    splits the TOTAL lane count across the selected providers; the
    #    per-job ``lanes`` (when present) is that total and overrides the
    #    global setting, otherwise the global setting is the total.
    #    Per-novel default_lanes and the legacy parallel_tabs key stay
    #    ignored in both modes.
    from summarizer.lanes import (
        DEFAULT_PARALLEL_LANES,
        MAX_PARALLEL_LANES,
        split_lanes,
    )

    if req is not None and req.lanes is not None:
        total_lanes = max(1, min(MAX_PARALLEL_LANES, int(req.lanes)))
    else:
        lanes_val = _read_json_setting(repo, "summarizer.parallel_lanes", DEFAULT_PARALLEL_LANES)
        try:
            total_lanes = max(1, min(MAX_PARALLEL_LANES, int(lanes_val)))
        except (TypeError, ValueError):
            total_lanes = DEFAULT_PARALLEL_LANES

    requested_ids: list[str] = []
    for pid in (req.provider_ids if req is not None else None) or []:
        if pid and pid not in requested_ids:
            requested_ids.append(pid)

    raw_allocations: list[tuple[str, Any, int]] = []
    if requested_ids:
        split = split_lanes(total_lanes, requested_ids)
        seen_browsers: dict[str, str] = {}
        # Existence check: resolve_provider_id returns the requested id
        # verbatim, so membership must be proven against the preset
        # registry (or the active provider, for a custom active site).
        from summarizer.presets import find_preset, parse_user_presets

        providers_row = repo.get_setting("summarizer.providers")
        user_presets = parse_user_presets(
            providers_row.value if providers_row is not None else None
        )
        active_cfg = load_provider_config(repo)
        for pid in requested_ids:
            is_active = pid.lower() in (
                str(active_cfg.id).lower(),
                str(active_cfg.name).lower(),
            )
            if not is_active and find_preset(pid, user_presets) is None:
                raise ValueError(
                    f"unknown summarizer provider {pid!r} — it does not match "
                    "any built-in or saved preset"
                )
            cfg = load_provider_config(repo, provider_id=pid)
            canonical = resolve_provider_id(repo, cfg, pid)
            lanes_n = split.get(pid, 0)
            if lanes_n < 1:
                continue  # fewer tabs than providers: zero-lane slice dropped
            browser_id = cfg.profile_dir or canonical
            other = seen_browsers.get(browser_id)
            if other is not None and other != canonical:
                raise ValueError(
                    f"providers {other!r} and {canonical!r} share browser "
                    f"profile {browser_id!r} — give one of them its own "
                    "provider id in Settings"
                )
            seen_browsers[browser_id] = canonical
            raw_allocations.append((canonical, cfg, lanes_n))
        if not raw_allocations:
            raise ValueError("no provider received any lanes for this job")
    else:
        # Legacy single-provider identity (canonical — survives the
        # Settings form dropping ``id`` from summarizer.provider; see
        # config.resolve_provider_id).
        requested_provider_id = req.provider_id if req and req.provider_id else None
        provider_cfg = load_provider_config(repo, provider_id=requested_provider_id)
        provider_id = resolve_provider_id(repo, provider_cfg, requested_provider_id)
        raw_allocations.append((provider_id, provider_cfg, total_lanes))

    provider_id, provider_cfg, _primary_lanes = raw_allocations[0]
    profile_hash = _sha256_short(provider_cfg.model_dump_json())

    # 2. Prompt preset per provider: provider mapping > legacy global >
    #    default. (req.preset_id is accepted for contract compatibility
    #    but ignored: Settings → Providers is the single control surface.)
    #    Each allocation stores its own resolved template so a queued job
    #    is immune to later Settings edits.
    allocations: list[ProviderLaneAllocation] = []
    for canonical, cfg, lanes_n in raw_allocations:
        resolved_i = resolve_prompt(
            repo,
            provider_id=canonical,
            explicit_custom_prompt=req.custom_prompt if req is not None else None,
        )
        preset_i = resolved_i.preset_id or DEFAULT_TEMPLATE
        prompt_i = resolved_i.template.strip() if isinstance(resolved_i.template, str) else None
        if prompt_i is not None and not prompt_i:
            prompt_i = None
        prompt_text_i = build_prompt(
            preset_i, chapter_title="", chapter_text="", custom_directive=prompt_i
        )
        allocations.append(
            ProviderLaneAllocation(
                provider_id=canonical,
                lanes=lanes_n,
                browser_id=cfg.profile_dir or canonical,
                preset_id=preset_i,
                custom_prompt=prompt_i,
                resolved_prompt_hash=_sha256_short(prompt_text_i),
                profile_hash=_sha256_short(cfg.model_dump_json()),
            )
        )
    preset_id = allocations[0].preset_id or DEFAULT_TEMPLATE
    custom_prompt = allocations[0].custom_prompt
    resolved_prompt_hash = allocations[0].resolved_prompt_hash
    custom_preset_row = _lookup_custom_preset(getattr(repo, "db_path", ""), preset_id)

    # 3. Language
    language = (
        (req.language if req and req.language else None)
        or (novel.default_language if novel and novel.default_language else None)
        or (novel.language if novel and novel.language else None)
        or (custom_preset_row.get("default_language") if custom_preset_row else None)
        or "en"
    )

    # 4. Lanes were resolved in step 1: per-job ``lanes`` when present,
    #    else the global ``summarizer.parallel_lanes`` setting (default 3,
    #    clamped 1..50). Per-novel ``default_lanes`` and legacy
    #    ``summarizer.parallel_tabs`` remain ignored in both modes.
    lanes = total_lanes

    # 5. Export format & flags
    export_format = _read_json_setting(repo, "export.default_format", "EPUB")
    if not isinstance(export_format, str) or not export_format:
        export_format = "EPUB"

    batching = bool(req.batching) if req and req.batching is not None else False
    split_long = bool(req.split_long_chapters) if req and req.split_long_chapters is not None else True
    glossary_enabled = bool(req.glossary_enabled) if req and req.glossary_enabled is not None else True

    # 6. Resolved prompt hash: the primary allocation's (computed above
    #    alongside every other provider's).

    browser_mode = _read_json_setting(repo, "browser.mode", "headed")
    if not isinstance(browser_mode, str):
        browser_mode = "headed"

    return JobConfigSnapshot(
        schema_version=1,
        preset_id=preset_id,
        custom_prompt=custom_prompt,
        provider_id=provider_id,
        provider_profile_version="1",
        provider_profile_hash=profile_hash,
        language=language,
        length_target=req.length_target if req else None,
        lanes=lanes,
        batching=batching,
        split_long_chapters=split_long,
        glossary_enabled=glossary_enabled,
        export_format=export_format.upper(),
        resolved_prompt_hash=resolved_prompt_hash,
        browser_id=provider_cfg.profile_dir or provider_id,
        browser_mode=browser_mode,
        app_build_id="1.0.0",
        backfilled=backfilled,
        provider_ids=[a.provider_id for a in allocations],
        provider_allocation=allocations,
    )


def get_or_backfill_snapshot(repo: Repository, job: Job) -> JobConfigSnapshot:
    """Return the job's stored snapshot, or backfill one for legacy rows."""
    if job.config_snapshot is not None:
        return job.config_snapshot
    # Legacy rows (reader regenerate, pre-snapshot jobs) backfill from the
    # same settings-only resolution as a fresh job.
    return resolve_job_snapshot(repo, novel_id=job.novel_id, backfilled=True)
