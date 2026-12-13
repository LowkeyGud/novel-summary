"""Plain text (.txt) novel chapter parser and importer (Phase 6)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple


@dataclass
class ParsedChapter:
    index: int
    title: str
    text: str
    word_count: int


@dataclass
class ParsedNovel:
    title: str
    author: Optional[str]
    chapters: List[ParsedChapter]


CHAPTER_HEADING_PATTERNS = [
    # English chapter patterns
    re.compile(
        r"^\s*(?:chapter|volume|book|act|part)\s+[\divxlcdm]+(?:\s*[:.\-—]\s*.*|\s*)$",
        re.IGNORECASE,
    ),
    re.compile(r"^\s*(?:prologue|epilogue|interlude|prelude|afterword)\s*$", re.IGNORECASE),
    re.compile(r"^\s*chapter\s+\d+.*$", re.IGNORECASE),
    # CJK chapter patterns: 第X章 / 第X回 / etc.
    re.compile(r"^\s*第\s*[0-9一二三四五六七八九十百千万零]+\s*[章回节卷集部].*$"),
]


def _decode_text(raw_bytes: bytes) -> str:
    """Detect encoding and decode text."""
    for enc in ("utf-8-sig", "utf-8", "cp1252", "gb18030", "big5", "latin1"):
        try:
            return raw_bytes.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def is_chapter_heading(line: str) -> bool:
    stripped = line.strip()
    if not stripped or len(stripped) > 120:
        return False
    return any(pat.match(stripped) for pat in CHAPTER_HEADING_PATTERNS)


def parse_txt_novel(raw_bytes: bytes, filename: str) -> ParsedNovel:
    """Parse text into chapters using regex patterns or word-chunk fallback."""
    text = _decode_text(raw_bytes)
    lines = [line.rstrip() for line in text.splitlines()]

    # Extract title and author from top lines
    fallback_title = Path(filename).stem.replace("_", " ").title()
    title = fallback_title
    author: Optional[str] = None

    line_idx = 0
    non_empty = []
    while line_idx < len(lines) and len(non_empty) < 10:
        l = lines[line_idx].strip()
        if l:
            non_empty.append((line_idx, l))
        line_idx += 1

    # Check for Author: / By: in top lines
    content_start_line = 0
    for idx, l in non_empty:
        lower = l.lower()
        if lower.startswith("author:") or lower.startswith("by:"):
            author = l.split(":", 1)[-1].strip()
            content_start_line = max(content_start_line, idx + 1)
        elif lower.startswith("title:"):
            title = l.split(":", 1)[-1].strip()
            content_start_line = max(content_start_line, idx + 1)

    # Search for chapter headings
    chapter_starts: List[Tuple[int, str]] = []  # (line_index, heading)
    for i in range(content_start_line, len(lines)):
        line = lines[i].strip()
        if is_chapter_heading(line):
            chapter_starts.append((i, line))

    parsed_chapters: List[ParsedChapter] = []

    if len(chapter_starts) >= 2:
        # Pattern matched chapters found
        for c_idx, (start_line, heading) in enumerate(chapter_starts):
            end_line = chapter_starts[c_idx + 1][0] if c_idx + 1 < len(chapter_starts) else len(lines)
            chapter_body = "\n".join(lines[start_line + 1 : end_line]).strip()
            # Normalize whitespace
            body_cleaned = re.sub(r"\n{3,}", "\n\n", chapter_body)
            words = len(body_cleaned.split())
            parsed_chapters.append(
                ParsedChapter(
                    index=c_idx + 1,
                    title=heading,
                    text=body_cleaned,
                    word_count=words,
                )
            )
    else:
        # Fallback chunking: split by word count (~2500 words per chapter)
        full_text = "\n".join(lines[content_start_line:]).strip()
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", full_text) if p.strip()]

        current_words = 0
        current_paras: List[str] = []
        c_num = 1

        for para in paragraphs:
            w_count = len(para.split())
            if current_words + w_count > 2500 and current_paras:
                chap_text = "\n\n".join(current_paras)
                parsed_chapters.append(
                    ParsedChapter(
                        index=c_num,
                        title=f"Chapter {c_num}",
                        text=chap_text,
                        word_count=current_words,
                    )
                )
                c_num += 1
                current_paras = [para]
                current_words = w_count
            else:
                current_paras.append(para)
                current_words += w_count

        if current_paras:
            chap_text = "\n\n".join(current_paras)
            parsed_chapters.append(
                ParsedChapter(
                    index=c_num,
                    title=f"Chapter {c_num}",
                    text=chap_text,
                    word_count=current_words,
                )
            )

    return ParsedNovel(
        title=title or fallback_title,
        author=author,
        chapters=parsed_chapters,
    )
