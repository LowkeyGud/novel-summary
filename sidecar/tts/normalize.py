"""Text normalization and sentence chunking for offline neural TTS."""

from __future__ import annotations

import re
import unicodedata

_ABBREV_MAP = {
    r"\bMr\.": "Mister",
    r"\bMrs\.": "Missus",
    r"\bMs\.": "Miz",
    r"\bDr\.": "Doctor",
    r"\bProf\.": "Professor",
    r"\bSt\.": "Saint",
    r"\bJr\.": "Junior",
    r"\bSr\.": "Senior",
    r"\betc\.": "et cetera",
    r"\be\.g\.": "for example",
    r"\bi\.e\.": "that is",
    r"\bvs\.": "versus",
}

_ABBREV_PATTERNS = [(re.compile(pat), repl) for pat, repl in _ABBREV_MAP.items()]
_SCENE_BREAK_RE = re.compile(r"^\s*(?:[\*\-_~=•·]{3,}|#\s*#\s*#)\s*$", re.MULTILINE)
_URL_RE = re.compile(r"https?://\S+")
_WHITESPACE_RE = re.compile(r"\s+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")


def normalize_tts_text(text: str) -> str:
    """Normalize prose for natural offline TTS synthesis."""
    if not text:
        return ""
    # Normalize unicode (NFKC) and smart quotes/dashes
    s = unicodedata.normalize("NFKC", text)
    s = s.replace("\u2018", "'").replace("\u2019", "'")
    s = s.replace("\u201c", '"').replace("\u201d", '"')
    s = s.replace("\u2014", ", ").replace("\u2013", ", ")
    s = s.replace("\u2026", "...")
    # Remove scene breaks and URLs
    s = _SCENE_BREAK_RE.sub(" ", s)
    s = _URL_RE.sub("", s)
    # Expand common abbreviations
    for pat, repl in _ABBREV_PATTERNS:
        s = pat.sub(repl, s)
    # Collapse whitespace
    s = _WHITESPACE_RE.sub(" ", s).strip()
    return s


def chunk_sentences(text: str, max_chars: int = 320) -> list[str]:
    """Split normalized text into sentence-sized chunks."""
    normalized = normalize_tts_text(text)
    if not normalized:
        return []
    raw_parts = _SENTENCE_SPLIT_RE.split(normalized)
    chunks: list[str] = []
    for part in raw_parts:
        part = part.strip()
        if not part:
            continue
        if len(part) <= max_chars:
            chunks.append(part)
        else:
            # Split long sentences on commas/semicolons
            subparts = re.split(r"(?<=[,;:])\s+", part)
            buf = ""
            for sub in subparts:
                if len(buf) + len(sub) + 1 <= max_chars:
                    buf = f"{buf} {sub}".strip() if buf else sub
                else:
                    if buf:
                        chunks.append(buf)
                    buf = sub
            if buf:
                chunks.append(buf)
    return chunks
