"""Export format options + output-directory resolution.

Two user-facing knobs live in the settings table and are read by
``POST /api/exports`` (and the export file-serving router):

* ``export.format_options`` — per-format document composition (EPUB / PDF /
  TXT). Each format carries its own model: shared typography knobs
  (chapter-heading template, paragraph style, fonts, drop cap) plus
  format-specific page/layout options, and an ordered ``sections`` list
  (``cover`` / ``toc`` / ``chapters``) that controls what goes into the
  document and in which order. The Settings UI renders it as a draggable
  section list; hand-edited JSON works too.
* ``export.directory`` — where artifacts are written. Empty/unset means the
  default ``<db dir>/exports``. ``~`` and environment variables are
  expanded. The file-serving router resolves the SAME directory so rows
  written to a custom location stay downloadable.

Every model validates leniently at LOAD time (unknown keys dropped, bad
values replaced by defaults) so a hand-edited settings row can never crash
an export; the settings PUT (routers/api.py) is the strict boundary and
422s on invalid payloads.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from db.repository import Repository

__all__ = [
    "DOCUMENT_SECTIONS",
    "EpubFormatOptions",
    "PdfFormatOptions",
    "TxtFormatOptions",
    "MarkdownFormatOptions",
    "HtmlFormatOptions",
    "ExportFormatOptions",
    "load_format_options",
    "resolve_output_dir",
    "validate_format_options_payload",
]

#: The draggable document sections (EPUB + PDF). ``chapters`` is always
#: present; cover/toc may be toggled off. Stored as an ordered list of these
#: tokens; the exporters build the document in exactly this order.
DOCUMENT_SECTIONS = ("cover", "toc", "chapters")

_HEADING_TEMPLATE_PLACEHOLDERS = ("{index}", "{title}")


class EpubFormatOptions(BaseModel):
    """EPUB document composition (shared knobs + EPUB-specific extras)."""

    sections: List[str] = Field(default_factory=lambda: list(DOCUMENT_SECTIONS))
    include_cover: bool = True
    include_toc: bool = True
    include_nav_page: bool = True  # the generated nav document in the spine
    chapter_heading_template: str = "Chapter {index}: {title}"
    include_chapter_numbers: bool = True
    paragraph_style: Literal["spaced", "indent"] = "spaced"
    font_family: Literal["serif", "sans"] = "serif"
    font_size_pt: int = Field(default=11, ge=6, le=28)
    drop_cap: bool = False

    @field_validator("sections")
    @classmethod
    def _check_sections(cls, value: List[str]) -> List[str]:
        if sorted(value) != sorted(DOCUMENT_SECTIONS):
            raise ValueError(
                "sections must be a permutation of: " + ", ".join(DOCUMENT_SECTIONS)
            )
        return value

    @field_validator("chapter_heading_template")
    @classmethod
    def _check_template(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("chapter_heading_template must not be empty")
        return value


class PdfFormatOptions(BaseModel):
    """PDF document composition (shared knobs + paged-media extras)."""

    sections: List[str] = Field(default_factory=lambda: list(DOCUMENT_SECTIONS))
    include_cover: bool = True
    include_toc: bool = True
    chapter_heading_template: str = "Chapter {index}: {title}"
    include_chapter_numbers: bool = True
    paragraph_style: Literal["spaced", "indent"] = "spaced"
    font_family: Literal["serif", "sans"] = "serif"
    font_size_pt: int = Field(default=11, ge=6, le=28)
    drop_cap: bool = False
    page_size: Literal["A4", "Letter"] = "A4"
    page_margins_cm: float = Field(default=2.0, ge=0.5, le=5.0)
    include_page_numbers: bool = True
    include_running_header: bool = True

    @field_validator("sections")
    @classmethod
    def _check_sections(cls, value: List[str]) -> List[str]:
        if sorted(value) != sorted(DOCUMENT_SECTIONS):
            raise ValueError(
                "sections must be a permutation of: " + ", ".join(DOCUMENT_SECTIONS)
            )
        return value

    @field_validator("chapter_heading_template")
    @classmethod
    def _check_template(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("chapter_heading_template must not be empty")
        return value


class TxtFormatOptions(BaseModel):
    """Plain-text layout (the frozen Phase 1 layout is now the default)."""

    include_title_header: bool = True
    chapter_heading_template: str = "Chapter {index}: {title}"
    include_chapter_numbers: bool = True
    separator: str = "-" * 20


class MarkdownFormatOptions(BaseModel):
    """Markdown document options."""

    include_title_header: bool = True
    include_toc: bool = True
    chapter_heading_template: str = "Chapter {index}: {title}"
    include_chapter_numbers: bool = True
    separator: str = "---"


class HtmlFormatOptions(BaseModel):
    """Single-file HTML document options."""

    sections: List[str] = Field(default_factory=lambda: list(DOCUMENT_SECTIONS))
    include_cover: bool = True
    include_toc: bool = True
    chapter_heading_template: str = "Chapter {index}: {title}"
    include_chapter_numbers: bool = True
    paragraph_style: Literal["spaced", "indent"] = "spaced"
    font_family: Literal["serif", "sans"] = "serif"
    font_size_pt: int = Field(default=11, ge=6, le=28)
    drop_cap: bool = False
    one_chapter_per_page: bool = True


class ExportFormatOptions(BaseModel):
    """The ``export.format_options`` settings value — one block per format."""

    epub: EpubFormatOptions = Field(default_factory=EpubFormatOptions)
    pdf: PdfFormatOptions = Field(default_factory=PdfFormatOptions)
    txt: TxtFormatOptions = Field(default_factory=TxtFormatOptions)
    markdown: MarkdownFormatOptions = Field(default_factory=MarkdownFormatOptions)
    html: HtmlFormatOptions = Field(default_factory=HtmlFormatOptions)


def _merged_model(model_cls: type[BaseModel], raw: Any) -> BaseModel:
    """Build one format block from a decoded JSON value, leniently.

    Unknown keys are dropped; a field whose value fails validation falls
    back to the default for that field (pydantic's ``ValidationError``
    covers the whole model, so defaults are applied per-key manually).
    """
    if not isinstance(raw, dict):
        return model_cls()
    fields = model_cls.model_fields
    clean = {key: value for key, value in raw.items() if key in fields}
    try:
        return model_cls.model_validate(clean)
    except Exception:
        # Validate key-by-key so one bad value does not reset the whole block.
        merged = {}
        defaults = model_cls()
        for key in fields:
            if key not in clean:
                continue
            single = {key: clean[key]}
            try:
                probe = model_cls.model_validate(single)
                merged[key] = getattr(probe, key)
            except Exception:
                pass  # bad value → keep the default
        for key in fields:
            merged.setdefault(key, getattr(defaults, key))
        return model_cls.model_validate(merged)


def load_format_options(repo: Optional[Repository]) -> ExportFormatOptions:
    """Read ``export.format_options`` from the settings table (lenient).

    Missing/corrupt rows yield the defaults — an unreadable setting must
    never block an export.
    """
    raw: Optional[str] = None
    if repo is not None:
        try:
            setting = repo.get_setting("export.format_options")
        except Exception:
            setting = None
        if setting is not None:
            raw = setting.value
    if not raw:
        return ExportFormatOptions()
    try:
        decoded = json.loads(raw)
    except ValueError:
        return ExportFormatOptions()
    if not isinstance(decoded, dict):
        return ExportFormatOptions()
    return ExportFormatOptions(
        epub=_merged_model(EpubFormatOptions, decoded.get("epub")),
        pdf=_merged_model(PdfFormatOptions, decoded.get("pdf")),
        txt=_merged_model(TxtFormatOptions, decoded.get("txt")),
        markdown=_merged_model(MarkdownFormatOptions, decoded.get("markdown")),
        html=_merged_model(HtmlFormatOptions, decoded.get("html")),
    )


def validate_format_options_payload(value: str) -> str:
    """Strict validation for the settings PUT; returns the canonical JSON.

    Raises ``ValueError`` with a precise message when the payload is not a
    valid ``export.format_options`` JSON object (routers/api.py turns that
    into a 422 detail).
    """
    decoded = json.loads(value)
    if not isinstance(decoded, dict):
        raise ValueError("export.format_options must be a JSON object")
    errors: List[str] = []
    blocks = (
        ("epub", EpubFormatOptions),
        ("pdf", PdfFormatOptions),
        ("txt", TxtFormatOptions),
        ("markdown", MarkdownFormatOptions),
        ("html", HtmlFormatOptions),
    )
    clean: dict[str, Any] = {}
    for name, model_cls in blocks:
        block = decoded.get(name, {})
        if not isinstance(block, dict):
            errors.append(f"export.format_options.{name} must be a JSON object")
            continue
        try:
            clean[name] = model_cls.model_validate(block).model_dump()
        except Exception as exc:
            errors.append(f"export.format_options.{name}: {exc}")
    unknown = set(decoded) - {name for name, _ in blocks}
    if unknown:
        errors.append(
            "unknown export.format_options key(s): " + ", ".join(sorted(unknown))
        )
    if errors:
        raise ValueError("; ".join(errors))
    return json.dumps(clean, separators=(",", ":"))


def resolve_output_dir(repo: Optional[Repository], db_dir: Path) -> Path:
    """The directory artifacts are written to.

    ``export.directory`` (a JSON string) wins when non-empty; ``~`` and
    environment variables are expanded. Unset/empty/corrupt → the default
    ``<db dir>/exports``.
    """
    raw: Optional[str] = None
    if repo is not None:
        try:
            setting = repo.get_setting("export.directory")
        except Exception:
            setting = None
        if setting is not None:
            raw = setting.value
    if raw:
        try:
            decoded = json.loads(raw)
        except ValueError:
            decoded = raw  # tolerate a bare (unquoted) path
        if isinstance(decoded, str) and decoded.strip():
            expanded = os.path.expanduser(os.path.expandvars(decoded.strip()))
            return Path(expanded)
    return Path(db_dir) / "exports"
