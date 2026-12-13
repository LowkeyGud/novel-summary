"""Unlimited custom prompt presets & per-provider preset resolution (Task 5)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from db.connection import connect
from db.repository import Repository
from routers.deps import get_repo, verify_token
from summarizer.prompt_presets import DEFAULT_PRESET, OUTPUT_CONTRACT, preset_catalog, validate_template

router = APIRouter(prefix="/api/prompts", dependencies=[Depends(verify_token)], tags=["prompts"])


class CustomPresetIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = ""
    template: str = Field(..., min_length=1)
    output_contract: str = ""
    default_language: str = "en"
    default_length: str = "standard"


class CustomPresetOut(BaseModel):
    id: str
    name: str
    description: str
    template: str
    output_contract: str
    default_language: str
    default_length: str
    sort_order: int
    is_builtin: bool


class ReorderPresetsIn(BaseModel):
    ids: List[str]


class ProviderPresetMappingIn(BaseModel):
    preset_id: Optional[str] = None
    response_parser: Optional[Dict[str, Any]] = None


class ProviderPresetMappingOut(BaseModel):
    provider_id: str
    preset_id: Optional[str] = None
    response_parser: Dict[str, Any] = Field(default_factory=dict)


class ResolvePresetOut(BaseModel):
    preset_id: str
    source: str  # job | novel | provider | global_default
    preset: Optional[CustomPresetOut] = None


def _conn(repo: Repository) -> sqlite3.Connection:
    return connect(repo.db_path)


def _seed_builtins_if_empty(conn: sqlite3.Connection) -> None:
    count = conn.execute("SELECT COUNT(*) FROM prompt_presets").fetchone()[0]
    if count > 0:
        return
    for idx, data in enumerate(preset_catalog({})):
        pid = data["id"]
        conn.execute(
            """
            INSERT OR IGNORE INTO prompt_presets
            (id, name, description, template, output_contract, default_language, default_length, sort_order, is_builtin)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                pid,
                data.get("name", pid),
                data.get("description", ""),
                data.get("template", ""),
                OUTPUT_CONTRACT,
                "en",
                "standard",
                idx,
            ),
        )
    conn.commit()


def _row_to_out(row: sqlite3.Row) -> CustomPresetOut:
    return CustomPresetOut(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        template=row["template"],
        output_contract=row["output_contract"],
        default_language=row["default_language"],
        default_length=row["default_length"],
        sort_order=row["sort_order"],
        is_builtin=bool(row["is_builtin"]),
    )


@router.get("/custom-presets", response_model=List[CustomPresetOut])
def list_custom_presets(repo: Repository = Depends(get_repo)) -> List[CustomPresetOut]:
    with _conn(repo) as conn:
        _seed_builtins_if_empty(conn)
        rows = conn.execute("SELECT * FROM prompt_presets ORDER BY sort_order ASC, created_at ASC").fetchall()
        return [_row_to_out(r) for r in rows]


@router.post("/custom-presets", response_model=CustomPresetOut, status_code=201)
def create_custom_preset(payload: CustomPresetIn, repo: Repository = Depends(get_repo)) -> CustomPresetOut:
    validate_template(payload.template)
    pid = f"custom_{uuid.uuid4().hex[:10]}"
    with _conn(repo) as conn:
        _seed_builtins_if_empty(conn)
        max_order = conn.execute("SELECT COALESCE(MAX(sort_order), -1) FROM prompt_presets").fetchone()[0]
        conn.execute(
            """
            INSERT INTO prompt_presets
            (id, name, description, template, output_contract, default_language, default_length, sort_order, is_builtin)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                pid,
                payload.name.strip(),
                payload.description.strip(),
                payload.template,
                payload.output_contract,
                payload.default_language,
                payload.default_length,
                max_order + 1,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM prompt_presets WHERE id = ?", (pid,)).fetchone()
        return _row_to_out(row)


@router.put("/custom-presets/{preset_id}", response_model=CustomPresetOut)
def update_custom_preset(preset_id: str, payload: CustomPresetIn, repo: Repository = Depends(get_repo)) -> CustomPresetOut:
    validate_template(payload.template)
    with _conn(repo) as conn:
        _seed_builtins_if_empty(conn)
        cur = conn.execute(
            """
            UPDATE prompt_presets
            SET name = ?, description = ?, template = ?, output_contract = ?,
                default_language = ?, default_length = ?, updated_at = datetime('now')
            WHERE id = ?
            """,
            (
                payload.name.strip(),
                payload.description.strip(),
                payload.template,
                payload.output_contract,
                payload.default_language,
                payload.default_length,
                preset_id,
            ),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail=f"Preset {preset_id!r} not found")
        conn.commit()
        row = conn.execute("SELECT * FROM prompt_presets WHERE id = ?", (preset_id,)).fetchone()
        return _row_to_out(row)


def resolve_provider_prompt(db_path: str, provider_id: Optional[str]) -> Optional[str]:
    """Return the mapped custom preset template for ``provider_id``, or None.

    Thin compatibility wrapper over
    ``summarizer.prompt_resolver.lookup_provider_mapping`` (which logs
    dangling mappings instead of failing silently).
    """
    from summarizer.prompt_resolver import lookup_provider_mapping

    mapping = lookup_provider_mapping(db_path, provider_id)
    if mapping is None:
        return None
    return (mapping["template"] or "").strip() or None


@router.delete("/custom-presets/{preset_id}")
def delete_custom_preset(preset_id: str, repo: Repository = Depends(get_repo)) -> Dict[str, Any]:
    with _conn(repo) as conn:
        cur = conn.execute("DELETE FROM prompt_presets WHERE id = ?", (preset_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail=f"Preset {preset_id!r} not found")
        conn.execute(
            "UPDATE provider_preset_mappings SET preset_id = NULL WHERE preset_id = ?",
            (preset_id,),
        )
        conn.commit()
        return {"deleted": True, "id": preset_id}


@router.post("/custom-presets/{preset_id}/duplicate", response_model=CustomPresetOut, status_code=201)
def duplicate_custom_preset(preset_id: str, repo: Repository = Depends(get_repo)) -> CustomPresetOut:
    with _conn(repo) as conn:
        _seed_builtins_if_empty(conn)
        src = conn.execute("SELECT * FROM prompt_presets WHERE id = ?", (preset_id,)).fetchone()
        if src is None:
            raise HTTPException(status_code=404, detail=f"Preset {preset_id!r} not found")
        new_id = f"custom_{uuid.uuid4().hex[:10]}"
        max_order = conn.execute("SELECT COALESCE(MAX(sort_order), -1) FROM prompt_presets").fetchone()[0]
        conn.execute(
            """
            INSERT INTO prompt_presets
            (id, name, description, template, output_contract, default_language, default_length, sort_order, is_builtin)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                new_id,
                f"{src['name']} (Copy)",
                src["description"],
                src["template"],
                src["output_contract"],
                src["default_language"],
                src["default_length"],
                max_order + 1,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM prompt_presets WHERE id = ?", (new_id,)).fetchone()
        return _row_to_out(row)


@router.post("/custom-presets/reorder")
def reorder_custom_presets(payload: ReorderPresetsIn, repo: Repository = Depends(get_repo)) -> Dict[str, Any]:
    with _conn(repo) as conn:
        for idx, pid in enumerate(payload.ids):
            conn.execute("UPDATE prompt_presets SET sort_order = ? WHERE id = ?", (idx, pid))
        conn.commit()
    return {"reordered": len(payload.ids)}


@router.post("/custom-presets/restore-defaults", response_model=List[CustomPresetOut])
def restore_default_presets(repo: Repository = Depends(get_repo)) -> List[CustomPresetOut]:
    with _conn(repo) as conn:
        for idx, data in enumerate(preset_catalog({})):
            pid = data["id"]
            conn.execute(
                """
                INSERT INTO prompt_presets
                (id, name, description, template, output_contract, default_language, default_length, sort_order, is_builtin)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    template = excluded.template,
                    output_contract = excluded.output_contract,
                    updated_at = datetime('now')
                """,
                (
                    pid,
                    data.get("name", pid),
                    data.get("description", ""),
                    data.get("template", ""),
                    OUTPUT_CONTRACT,
                    "en",
                    "standard",
                    idx,
                ),
            )
        conn.commit()
        rows = conn.execute("SELECT * FROM prompt_presets ORDER BY sort_order ASC").fetchall()
        return [_row_to_out(r) for r in rows]


@router.get("/custom-presets/export")
def export_custom_presets(repo: Repository = Depends(get_repo)) -> Dict[str, Any]:
    presets = [p.model_dump() for p in list_custom_presets(repo)]
    return {"version": 1, "presets": presets}


@router.post("/custom-presets/import")
def import_custom_presets(payload: Dict[str, Any], repo: Repository = Depends(get_repo)) -> Dict[str, Any]:
    items = payload.get("presets") or []
    if not isinstance(items, list):
        raise HTTPException(status_code=422, detail="presets must be a list")
    imported = 0
    with _conn(repo) as conn:
        for item in items:
            if not isinstance(item, dict) or not item.get("name") or not item.get("template"):
                continue
            validate_template(str(item["template"]))
            pid = str(item.get("id") or f"custom_{uuid.uuid4().hex[:10]}")
            conn.execute(
                """
                INSERT INTO prompt_presets
                (id, name, description, template, output_contract, default_language, default_length, sort_order, is_builtin)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    template = excluded.template,
                    output_contract = excluded.output_contract,
                    default_language = excluded.default_language,
                    default_length = excluded.default_length,
                    updated_at = datetime('now')
                """,
                (
                    pid,
                    str(item["name"]),
                    str(item.get("description", "")),
                    str(item["template"]),
                    str(item.get("output_contract", "")),
                    str(item.get("default_language", "en")),
                    str(item.get("default_length", "standard")),
                    int(item.get("sort_order", 0)),
                ),
            )
            imported += 1
        conn.commit()
    return {"imported": imported}


@router.get("/provider-preset/{provider_id}", response_model=ProviderPresetMappingOut)
@router.get("/provider-presets/{provider_id}", response_model=ProviderPresetMappingOut)
def get_provider_preset(provider_id: str, repo: Repository = Depends(get_repo)) -> ProviderPresetMappingOut:
    with _conn(repo) as conn:
        row = conn.execute(
            "SELECT * FROM provider_preset_mappings WHERE provider_id = ?", (provider_id,)
        ).fetchone()
        if row is None:
            return ProviderPresetMappingOut(provider_id=provider_id)
        try:
            parser = json.loads(row["response_parser_json"] or "{}")
        except ValueError:
            parser = {}
        return ProviderPresetMappingOut(
            provider_id=provider_id,
            preset_id=row["preset_id"],
            response_parser=parser if isinstance(parser, dict) else {},
        )


@router.put("/provider-preset/{provider_id}", response_model=ProviderPresetMappingOut)
@router.put("/provider-presets/{provider_id}", response_model=ProviderPresetMappingOut)
def put_provider_preset(provider_id: str, payload: ProviderPresetMappingIn, repo: Repository = Depends(get_repo)) -> ProviderPresetMappingOut:
    preset_id = payload.preset_id.strip() if payload.preset_id else None
    # Reject mappings for providers that do not exist — an orphan row (typo,
    # display name, wiped "custom" identity) would otherwise save silently
    # and never be consulted by any job.
    try:
        from summarizer.presets import all_presets, parse_user_presets

        providers_row = repo.get_setting("summarizer.providers")
        known_ids = {
            str(p["id"])
            for p in all_presets(
                parse_user_presets(providers_row.value if providers_row is not None else None)
            )
        }
    except Exception:
        known_ids = set()
    if known_ids and provider_id not in known_ids:
        raise HTTPException(
            status_code=422,
            detail=(
                f"unknown provider {provider_id!r}; valid providers: "
                + ", ".join(sorted(known_ids))
            ),
        )
    with _conn(repo) as conn:
        if preset_id is not None:
            _seed_builtins_if_empty(conn)
            exists = conn.execute("SELECT 1 FROM prompt_presets WHERE id = ?", (preset_id,)).fetchone()
            if exists is None:
                raise HTTPException(status_code=404, detail=f"Prompt preset '{preset_id}' not found")

        if payload.response_parser is None:
            existing = conn.execute(
                "SELECT response_parser_json FROM provider_preset_mappings WHERE provider_id = ?",
                (provider_id,),
            ).fetchone()
            try:
                effective_parser: Dict[str, Any] = json.loads(existing["response_parser_json"] or "{}") if existing else {}
            except ValueError:
                effective_parser = {}
            if not isinstance(effective_parser, dict):
                effective_parser = {}
        else:
            effective_parser = payload.response_parser

        conn.execute(
            """
            INSERT INTO provider_preset_mappings (provider_id, preset_id, response_parser_json, updated_at)
            VALUES (?, ?, ?, datetime('now'))
            ON CONFLICT(provider_id) DO UPDATE SET
                preset_id = excluded.preset_id,
                response_parser_json = excluded.response_parser_json,
                updated_at = datetime('now')
            """,
            (provider_id, preset_id, json.dumps(effective_parser)),
        )
        conn.commit()
    return ProviderPresetMappingOut(
        provider_id=provider_id,
        preset_id=preset_id,
        response_parser=effective_parser,
    )


@router.get("/resolve", response_model=ResolvePresetOut)
def resolve_preset(
    novel_id: Optional[int] = Query(default=None),
    provider_id: Optional[str] = Query(default=None),
    job_id: Optional[int] = Query(default=None),
    repo: Repository = Depends(get_repo),
) -> ResolvePresetOut:
    """Resolve effective preset: provider > legacy global > default.

    ``novel_id``/``job_id`` are accepted for compatibility but ignored —
    Settings → Providers is the only prompt-preset control surface.
    Delegates to ``summarizer.prompt_resolver.resolve_prompt`` — the same
    chain the job snapshot builder uses — so this diagnostic endpoint can
    never disagree with what a job actually sends.
    """
    from summarizer.prompt_resolver import resolve_prompt

    with _conn(repo) as conn:
        _seed_builtins_if_empty(conn)

    resolved = resolve_prompt(repo, provider_id=provider_id)
    source_map = {
        "job": "job",
        "provider": "provider",
        "global": "global_default",
        "default": "global_default",
    }
    with _conn(repo) as conn:
        if (
            resolved.template is not None
            and resolved.preset_id
            and resolved.preset_id != "custom"
        ):
            chosen_id = resolved.preset_id
            source = source_map.get(resolved.source, "global_default")
            preset_row = conn.execute(
                "SELECT * FROM prompt_presets WHERE id = ?", (chosen_id,)
            ).fetchone()
            if preset_row is None:
                chosen_id = DEFAULT_PRESET
                source = "global_default"
                preset_row = conn.execute(
                    "SELECT * FROM prompt_presets WHERE id = ?", (chosen_id,)
                ).fetchone()
        else:
            chosen_id = DEFAULT_PRESET
            source = "global_default"
            preset_row = conn.execute(
                "SELECT * FROM prompt_presets WHERE id = ?", (chosen_id,)
            ).fetchone()
        return ResolvePresetOut(
            preset_id=chosen_id,
            source=source,
            preset=_row_to_out(preset_row) if preset_row else None,
        )
