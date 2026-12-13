"""Provider presets (reader v4, additive).

The summarizer engine is already 100 % selector-driven, so "multiple
providers" is storage plus a UI:

* Built-ins ship in ``summarizer.presets`` (ChatGPT, Duck.ai, Google Gemini)
  — read-only.
* User presets live in the ``summarizer.providers`` settings row (JSON list).
* Applying a preset writes the resolved config into ``summarizer.provider``
  and records the id in ``summarizer.provider_id``. Nothing else in the
  summarizer changes, so a broken/removed preset can never break a job that
  was configured the old way.

Applying during a running job is refused (409): one run must talk to exactly
one site, otherwise a mixed-methodology run is impossible to reason about.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from contracts.entities import (
    DuplicatePresetRequest,
    ImportPresetRequest,
    ProviderPreset,
    ProviderPresetListResponse,
    Setting,
)
from db.repository import Repository
from routers.deps import get_repo, verify_token
from summarizer.presets import (
    BUILTIN_PRESETS,
    PRESET_ID_PATTERN,
    all_presets,
    export_preset_payload,
    extract_strategies,
    find_preset,
    normalize_preset,
    parse_user_presets,
    preset_config,
)

router = APIRouter(prefix="/api", dependencies=[Depends(verify_token)])

USER_PRESETS_KEY = "summarizer.providers"
PROVIDER_KEY = "summarizer.provider"
PROVIDER_ID_KEY = "summarizer.provider_id"
MAX_USER_PRESETS = 50


class SavePresetRequest(BaseModel):
    """Body of POST /api/summarizer/presets — snapshot the applied config."""

    id: str = Field(description="URL-safe id, e.g. 'my-chat'")
    name: str = Field(description="Human label shown in the picker")


class UpdatePresetRequest(BaseModel):
    """Body of PUT /api/summarizer/presets/{id} — full replacement."""

    name: str
    url: str
    selectors: Dict[str, str]
    timing: Dict[str, float] = Field(default_factory=dict)


def _read_user_presets(repo: Repository) -> List[Dict[str, Any]]:
    setting = repo.get_setting(USER_PRESETS_KEY)
    return parse_user_presets(setting.value if setting is not None else None)


def _write_user_presets(repo: Repository, presets: List[Dict[str, Any]]) -> None:
    repo.set_setting(USER_PRESETS_KEY, json.dumps(presets, indent=2))


def _applied_id(repo: Repository) -> Optional[str]:
    setting = repo.get_setting(PROVIDER_ID_KEY)
    if setting is None:
        return None
    try:
        decoded = json.loads(setting.value)
    except (TypeError, ValueError):
        return None
    return decoded if isinstance(decoded, str) and decoded else None


def _to_model(preset: Dict[str, Any], applied_id: Optional[str]) -> ProviderPreset:
    return ProviderPreset(
        id=str(preset["id"]),
        name=str(preset["name"]),
        url=str(preset["url"]),
        selectors={str(k): str(v) for k, v in preset.get("selectors", {}).items()},
        timing={
            str(k): float(v)
            for k, v in preset.get("timing", {}).items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        },
        builtin=bool(preset.get("builtin", False)),
        applied=preset["id"] == applied_id,
        verified=bool(preset.get("verified", True)),
        note=preset.get("note"),
        profile_dir=preset.get("profile_dir"),
        strategies=extract_strategies(preset),
    )


def _validate_config(config: Any) -> None:
    """Reuse the settings validator so presets cannot introduce a bad config."""
    from routers.api import _provider_config_errors  # lazy: avoid import cycle

    errors = _provider_config_errors(config)
    if errors:
        raise HTTPException(status_code=422, detail="; ".join(errors))


@router.get(
    "/summarizer/presets",
    response_model=ProviderPresetListResponse,
    tags=["summarizer"],
)
def list_provider_presets(
    repo: Repository = Depends(get_repo),
) -> ProviderPresetListResponse:
    """Built-in + user presets, with the applied one flagged.

    Never 500s on a corrupt ``summarizer.providers`` row: unparsable entries
    are dropped by ``parse_user_presets`` and the built-ins still list.
    """
    applied_id = _applied_id(repo)
    presets = all_presets(_read_user_presets(repo))
    return ProviderPresetListResponse(
        presets=[_to_model(preset, applied_id) for preset in presets],
        applied_id=applied_id,
    )


@router.post(
    "/summarizer/presets/{preset_id}/apply",
    response_model=Setting,
    tags=["summarizer"],
)
def apply_provider_preset(
    preset_id: str,
    repo: Repository = Depends(get_repo),
) -> Setting:
    """Write a preset into ``summarizer.provider`` (the engine's only input)."""
    user_presets = _read_user_presets(repo)
    preset = find_preset(preset_id, user_presets)
    if preset is None:
        raise HTTPException(status_code=404, detail=f"preset {preset_id} not found")
    if repo.has_any_active_jobs():
        raise HTTPException(
            status_code=409,
            detail=(
                "a summarization job is running — finish or cancel it before "
                "switching provider (one run must stay on one site)"
            ),
        )
    config = preset_config(preset, include_profile=True)
    _validate_config(config)
    setting = repo.set_setting(PROVIDER_KEY, json.dumps(config, indent=2))
    repo.set_setting(PROVIDER_ID_KEY, json.dumps(preset_id))
    return setting


@router.post(
    "/summarizer/presets",
    response_model=ProviderPresetListResponse,
    status_code=201,
    tags=["summarizer"],
)
def save_current_as_preset(
    payload: SavePresetRequest,
    repo: Repository = Depends(get_repo),
) -> ProviderPresetListResponse:
    """Snapshot the CURRENT ``summarizer.provider`` config as a user preset."""
    preset_id = payload.id.strip()
    if not PRESET_ID_PATTERN.match(preset_id):
        raise HTTPException(
            status_code=422,
            detail="preset id must be lowercase letters, digits and dashes (max 41)",
        )
    user_presets = _read_user_presets(repo)
    if preset_id in BUILTIN_PRESETS or any(p["id"] == preset_id for p in user_presets):
        raise HTTPException(status_code=409, detail=f"preset {preset_id} already exists")
    if len(user_presets) >= MAX_USER_PRESETS:
        raise HTTPException(
            status_code=422, detail=f"at most {MAX_USER_PRESETS} custom presets"
        )
    current = repo.get_setting(PROVIDER_KEY)
    if current is None:
        raise HTTPException(status_code=422, detail="no provider config to save yet")
    try:
        decoded = json.loads(current.value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=422, detail="the current provider config is not valid JSON"
        ) from exc
    _validate_config(decoded)
    candidate = {
        "id": preset_id,
        "name": payload.name.strip()[:120] or preset_id,
        "url": decoded.get("url"),
        "selectors": decoded.get("selectors"),
        "timing": decoded.get("timing"),
        "note": decoded.get("note"),
        "profile_dir": decoded.get("profile_dir") or preset_id,
        "strategies": extract_strategies(decoded),
        "verified": True,
    }
    normalized = normalize_preset(candidate)
    if normalized is None:
        raise HTTPException(status_code=422, detail="the current provider config is incomplete")
    user_presets.append(normalized)
    _write_user_presets(repo, user_presets)
    return ProviderPresetListResponse(
        presets=[_to_model(p, _applied_id(repo)) for p in all_presets(user_presets)],
        applied_id=_applied_id(repo),
    )


@router.put(
    "/summarizer/presets/{preset_id}",
    response_model=ProviderPresetListResponse,
    tags=["summarizer"],
)
def update_provider_preset(
    preset_id: str,
    payload: UpdatePresetRequest,
    repo: Repository = Depends(get_repo),
) -> ProviderPresetListResponse:
    """Edit a USER preset's config. Built-ins are immutable (409)."""
    if preset_id in BUILTIN_PRESETS:
        raise HTTPException(
            status_code=409,
            detail="built-in presets cannot be edited — duplicate it instead",
        )
    user_presets = _read_user_presets(repo)
    index = next((i for i, p in enumerate(user_presets) if p["id"] == preset_id), None)
    if index is None:
        raise HTTPException(status_code=404, detail=f"preset {preset_id} not found")
    candidate = {
        "id": preset_id,
        "name": payload.name,
        "url": payload.url,
        "selectors": payload.selectors,
        "timing": payload.timing,
        "verified": True,
    }
    normalized = normalize_preset(candidate)
    if normalized is None:
        raise HTTPException(
            status_code=422,
            detail="a preset needs a name, an http(s) URL and input/send_button/response_container selectors",
        )
    _validate_config(preset_config(normalized))
    user_presets[index] = normalized
    _write_user_presets(repo, user_presets)
    return ProviderPresetListResponse(
        presets=[_to_model(p, _applied_id(repo)) for p in all_presets(user_presets)],
        applied_id=_applied_id(repo),
    )


@router.delete(
    "/summarizer/presets/{preset_id}",
    response_model=ProviderPresetListResponse,
    tags=["summarizer"],
)
def delete_provider_preset(
    preset_id: str,
    repo: Repository = Depends(get_repo),
) -> ProviderPresetListResponse:
    """Delete a USER preset. The applied config stays as-is (never lost)."""
    if preset_id in BUILTIN_PRESETS:
        raise HTTPException(status_code=409, detail="built-in presets cannot be deleted")
    user_presets = _read_user_presets(repo)
    remaining = [p for p in user_presets if p["id"] != preset_id]
    if len(remaining) == len(user_presets):
        raise HTTPException(status_code=404, detail=f"preset {preset_id} not found")
    _write_user_presets(repo, remaining)
    # The deleted provider's prompt mapping goes with it — otherwise a later
    # preset re-created under the same id would silently resurrect it.
    delete_mapping = getattr(repo, "delete_provider_preset_mapping", None)
    if callable(delete_mapping):
        delete_mapping(preset_id)
    if _applied_id(repo) == preset_id:
        # The config row itself is untouched — only the provenance label goes.
        repo.set_setting(PROVIDER_ID_KEY, json.dumps("custom"))
    return ProviderPresetListResponse(
        presets=[_to_model(p, _applied_id(repo)) for p in all_presets(remaining)],
        applied_id=_applied_id(repo),
    )


@router.post(
    "/summarizer/presets/import",
    response_model=ProviderPresetListResponse,
    status_code=201,
    tags=["summarizer"],
)
def import_provider_preset(
    payload: ImportPresetRequest,
    repo: Repository = Depends(get_repo),
) -> ProviderPresetListResponse:
    """Import a ProviderProfile JSON object into user presets."""
    raw = dict(payload.profile)
    raw["builtin"] = False
    preset_id = str(raw.get("id") or "").strip().lower()
    if not PRESET_ID_PATTERN.match(preset_id):
        raise HTTPException(
            status_code=422,
            detail="imported profile id must be lowercase letters, digits and dashes (max 41)",
        )
    raw["id"] = preset_id
    if preset_id in BUILTIN_PRESETS:
        raise HTTPException(
            status_code=409,
            detail=f"'{preset_id}' is a built-in preset id — rename id before importing",
        )
    normalized = normalize_preset(raw, builtin=False)
    if normalized is None:
        raise HTTPException(
            status_code=422,
            detail="imported profile needs name, url, and input/send_button/response_container selectors",
        )
    _validate_config(preset_config(normalized))
    user_presets = _read_user_presets(repo)
    existing_idx = next((i for i, p in enumerate(user_presets) if p["id"] == preset_id), None)
    if existing_idx is not None:
        if not payload.overwrite:
            raise HTTPException(status_code=409, detail=f"preset {preset_id} already exists")
        user_presets[existing_idx] = normalized
    else:
        if len(user_presets) >= MAX_USER_PRESETS:
            raise HTTPException(
                status_code=422, detail=f"at most {MAX_USER_PRESETS} custom presets"
            )
        user_presets.append(normalized)
    _write_user_presets(repo, user_presets)
    return ProviderPresetListResponse(
        presets=[_to_model(p, _applied_id(repo)) for p in all_presets(user_presets)],
        applied_id=_applied_id(repo),
    )


@router.post(
    "/summarizer/presets/{preset_id}/duplicate",
    response_model=ProviderPresetListResponse,
    status_code=201,
    tags=["summarizer"],
)
def duplicate_provider_preset(
    preset_id: str,
    payload: DuplicatePresetRequest,
    repo: Repository = Depends(get_repo),
) -> ProviderPresetListResponse:
    """Clone any built-in or user preset into a new editable user preset."""
    user_presets = _read_user_presets(repo)
    source = find_preset(preset_id, user_presets)
    if source is None:
        raise HTTPException(status_code=404, detail=f"preset {preset_id} not found")
    new_id = payload.id.strip().lower()
    if not PRESET_ID_PATTERN.match(new_id):
        raise HTTPException(
            status_code=422,
            detail="preset id must be lowercase letters, digits and dashes (max 41)",
        )
    if new_id in BUILTIN_PRESETS or any(p["id"] == new_id for p in user_presets):
        raise HTTPException(status_code=409, detail=f"preset {new_id} already exists")
    if len(user_presets) >= MAX_USER_PRESETS:
        raise HTTPException(
            status_code=422, detail=f"at most {MAX_USER_PRESETS} custom presets"
        )
    cloned = dict(source)
    cloned["id"] = new_id
    cloned["name"] = (payload.name or f"{source['name']} Copy").strip()[:120]
    cloned["builtin"] = False
    cloned["profile_dir"] = new_id
    normalized = normalize_preset(cloned, builtin=False)
    if normalized is None:
        raise HTTPException(status_code=422, detail="source preset could not be duplicated")
    user_presets.append(normalized)
    _write_user_presets(repo, user_presets)
    # Carry the source's prompt-preset mapping to the copy so duplicating a
    # configured provider does not silently fall back to the default prompt.
    get_mapping = getattr(repo, "get_provider_preset_mapping", None)
    set_mapping = getattr(repo, "set_provider_preset_mapping", None)
    if callable(get_mapping) and callable(set_mapping):
        mapping = get_mapping(preset_id)
        if mapping is not None and mapping.get("preset_id"):
            set_mapping(
                new_id,
                mapping["preset_id"],
                mapping.get("response_parser_json") or "{}",
            )
    return ProviderPresetListResponse(
        presets=[_to_model(p, _applied_id(repo)) for p in all_presets(user_presets)],
        applied_id=_applied_id(repo),
    )


@router.get(
    "/summarizer/presets/{preset_id}/export",
    tags=["summarizer"],
)
def export_provider_preset(
    preset_id: str,
    repo: Repository = Depends(get_repo),
) -> Dict[str, Any]:
    """Export one preset/profile as portable ProviderProfile JSON."""
    preset = find_preset(preset_id, _read_user_presets(repo))
    if preset is None:
        raise HTTPException(status_code=404, detail=f"preset {preset_id} not found")
    return export_preset_payload(preset)


__all__ = ["router"]
