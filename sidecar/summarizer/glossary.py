"""Consistency memory (glossary) for cross-chapter coherence (B3).

Across 100+ chapters, an AI chat forgets naming. The glossary keeps the
novel's established terms and is injected at the top of every prompt so
summaries never contradict each other ("Eldoria" stays "Eldoria", never
"the capital" one chapter and "Eldora" the next).

Extraction is deliberately NAIVE (per the B3 spec): capitalized noun phrases
not already in the glossary. Two capture strategies, low false-positive by
construction:

* **Multi-word phrases** — 2–3 consecutive capitalized words ("Iron Gate",
  "Azure Peak Sect") are accepted wherever they appear (a whole phrase
  capitalized mid-sentence is almost always a proper noun).
* **Single words** — accepted only in a mid-sentence position (preceded by a
  lowercase word, comma, colon or closing quote) or when appearing at least
  twice in the text. A word capitalized only at sentence start is unproven
  and stays out — that is what keeps "But", "Then", "The" out without a
  hand-maintained stopword mountain. A small stopword set still guards the
  remaining cases.

Persistence goes through ``Repository.upsert_glossary_term`` after every
chapter; injection happens in ``prompts.build_prompt``.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, List, Optional, Set

# Capitalized words that are almost never proper nouns even mid-sentence.
STOPWORD_TERMS: Set[str] = {
    # articles / pronouns / conjunctions — sentence furniture
    "The", "A", "An", "It", "He", "She", "They", "We", "You", "I",
    "His", "Her", "Their", "Our", "My", "This", "That", "These", "Those",
    "There", "Then", "But", "And", "When", "While", "After", "Before",
    "If", "Not", "Yes", "Now", "So", "As",
    # question words
    "What", "Who", "How", "Why", "Where", "Which",
    # number words
    "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
    "Ten", "Eleven", "Twelve",
    # structural / calendar words common in novel prose
    "Chapter", "Summary", "Part", "Volume", "Book", "Arc",
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
    "January", "February", "March", "April", "June", "July", "August",
    "September", "October", "November", "December",
    "English", "Chinese", "Japanese", "Korean",
}

#: Multi-word capitalized phrases (2–3 words, light connectives allowed).
#: NOTE: no ``.`` in the token class — a sentence-ending period must not glue
#: two sentences into a fake phrase ("Vexley. Eldoria").
_MULTI_WORD_RE = re.compile(
    r"\b([A-Z][\w'’&-]*)(?:\s+(?:(?:of|the|and|de|del|van|von|zu|al)\s+)?([A-Z][\w'’&-]*))(?:\s+([A-Z][\w'’&-]*))?"
)

#: A capitalized word preceded by a lowercase word or mid-sentence
#: punctuation — i.e. NOT at a sentence start.
_MID_SENTENCE_CAP_RE = re.compile(
    r"(?:[a-z0-9,;:\"'’”)\]]\s+)([A-Z][\w'’-]{2,})\b"
)

#: Any capitalized word — used for the "appears ≥ 2 times" fallback.
_ANY_CAP_RE = re.compile(r"\b[A-Z][\w'’-]{2,}\b")

_PUNCT_SUFFIX_RE = re.compile(r"[.,;:!?'\"’”)\]]+$")


_LEADING_ARTICLE_RE = re.compile(r"^(the|a|an)\s+", re.IGNORECASE)


def _clean_token(token: str) -> str:
    """Trim sentence punctuation and trailing possessives from a token."""
    token = _PUNCT_SUFFIX_RE.sub("", token)
    if token.endswith(("'s", "’s")):
        token = token[:-2]
    return token


def _strip_leading_article(phrase: str) -> str:
    """'The Iron Gate' → 'Iron Gate' (an article is not part of a name)."""
    return _LEADING_ARTICLE_RE.sub("", phrase)


def _is_acceptable(term: str, text: str) -> bool:
    if len(term) < 3:
        return False
    if not re.match(r"^[A-Z]", term):
        return False
    if term in STOPWORD_TERMS:
        return False
    # Pure uppercase acronyms of 2 chars ("IT", "OK") are noise; longer
    # acronyms (3+) like "ABC" are kept — webnovels use them for skills.
    if term.isupper() and len(term) < 3:
        return False
    # Reject mixed shapes like "Oh-Alice" and standalone "I".
    if term == "I":
        return False
    return True


def extract_terms(
    summary_text: str,
    existing_glossary: Iterable[str],
    max_terms: int = 8,
) -> List[str]:
    """Extract new capitalized noun phrases from a summary.

    ``existing_glossary`` — the terms already stored for this novel
    (case-insensitive comparison). Returns newly seen terms only, in order
    of first appearance, capped at ``max_terms``.
    """
    if not summary_text or not summary_text.strip():
        return []
    known = {term.casefold() for term in existing_glossary}
    seen: Set[str] = set()
    found: List[str] = []
    phrase_words: Set[str] = set()

    def _add(candidate: str, *, is_phrase: bool = False) -> None:
        candidate = _clean_token(candidate)
        if is_phrase:
            candidate = _strip_leading_article(candidate)
            parts = [part.casefold() for part in candidate.split()]
            # A phrase headed or tailed by sentence furniture ("But and
            # Then", "Chapter Three") is prose noise, not a name.
            first_word = candidate.split(maxsplit=1)[0] if candidate else ""
            last_word = candidate.split()[-1] if candidate else ""
            if not candidate or first_word in STOPWORD_TERMS or last_word in STOPWORD_TERMS:
                return
            phrase_words.update(parts)
        if not _is_acceptable(candidate, summary_text):
            return
        key = candidate.casefold()
        if key in known or key in seen:
            return
        seen.add(key)
        found.append(candidate)

    # 1) Multi-word phrases first (highest confidence).
    for match in _MULTI_WORD_RE.finditer(summary_text):
        phrase = " ".join(part for part in match.groups() if part)
        _add(phrase, is_phrase=True)

    # 2) Mid-sentence single capitalized words — but not words that belong
    #    to an already-captured phrase ("iron"/"gate" of "Iron Gate").
    for match in _MID_SENTENCE_CAP_RE.finditer(summary_text):
        token = _clean_token(match.group(1))
        if token.casefold() in phrase_words:
            continue
        _add(token)

    # 3) Fallback: single capitalized words appearing at least twice
    #    anywhere (catches chapter-opening proper nouns).
    counts: dict = {}
    for match in _ANY_CAP_RE.finditer(summary_text):
        counts[match.group(0)] = counts.get(match.group(0), 0) + 1
    for token, count in counts.items():
        if count < 2 or _clean_token(token).casefold() in phrase_words:
            continue
        _add(token)

    return found[:max_terms]


def build_glossary_prompt(glossary: Iterable[Any]) -> str:
    """Format the glossary for injection at the top of a summarization prompt.

    ``glossary`` — iterable of objects with ``term``/``definition``/
    ``term_type`` attributes (``GlossaryTerm`` models, or plain tuples via
    ``_GlossaryLine`` in tests). Returns ``""`` for an empty glossary so
    prompts carry no dangling header.
    """
    lines: List[str] = []
    for entry in glossary:
        term = (getattr(entry, "term", None) or "").strip()
        if not term:
            continue
        term_type = (getattr(entry, "term_type", None) or "").strip()
        definition = (getattr(entry, "definition", None) or "").strip()
        label = term_type.capitalize() if term_type else "Term"
        line = f"- {label}: {term}"
        if definition:
            line += f" — {definition}"
        lines.append(line)
    if not lines:
        return ""
    return "Known terms for this novel:\n" + "\n".join(lines)


def update_glossary_from_summary(
    repo: Any,
    novel_id: int,
    chapter_index: int,
    summary_text: str,
    max_terms: int = 8,
) -> List[Any]:
    """Extract new terms from a freshly saved summary and persist them.

    Called by the batcher after every successful chapter. Returns the
    upserted :class:`GlossaryTerm` rows (newly introduced terms only —
    existing terms are left untouched).
    """
    existing = [term.term for term in repo.get_glossary(novel_id)]
    new_terms = extract_terms(summary_text, existing, max_terms=max_terms)
    upserted: List[Any] = []
    for term in new_terms:
        upserted.append(
            repo.upsert_glossary_term(
                novel_id,
                term,
                definition=None,
                term_type=None,
                first_seen_chapter=chapter_index,
            )
        )
    return upserted
