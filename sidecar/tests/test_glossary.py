"""Tests for the consistency memory (glossary) — B3.

Uses the real Repository fixture for persistence tests; extraction is pure
string logic.
"""

from __future__ import annotations

from contracts.entities import GlossaryTerm
from summarizer.glossary import (
    build_glossary_prompt,
    extract_terms,
    update_glossary_from_summary,
)

LONG_SUMMARY = (
    "Lin Feng breached the iron gate of Eldoria and confronted Vexley. "
    "Eldoria's council summoned Lin Feng again at dawn, and Vexley laughed. "
    "The Iron Gate collapsed behind them."
)


# ---------------------------------------------------------------------------
# extract_terms
# ---------------------------------------------------------------------------


def test_multiword_phrases_captured_anywhere():
    terms = extract_terms(LONG_SUMMARY, existing_glossary=[])
    lowered = {t.casefold() for t in terms}
    assert "lin feng" in lowered
    assert "iron gate" in lowered


def test_mid_sentence_single_word_captured():
    terms = extract_terms(LONG_SUMMARY, existing_glossary=[])
    lowered = {t.casefold() for t in terms}
    assert "eldoria" in lowered
    assert "vexley" in lowered


def test_sentence_start_word_only_captured_when_repeated():
    # "Eldoria" opens a sentence AND appears mid-sentence/repeated → in.
    # "Dawn" appears once at sentence start only → out.
    terms = extract_terms(
        "Dawn broke over the city. Then Eldoria burned. The guards fled "
        "while Eldoria's defenders rallied.",
        existing_glossary=[],
    )
    lowered = {t.casefold() for t in terms}
    assert "eldoria" in lowered
    assert "dawn" not in lowered


def test_existing_glossary_terms_excluded():
    terms = extract_terms(LONG_SUMMARY, existing_glossary=["Lin Feng", "eldoria"])
    lowered = {t.casefold() for t in terms}
    assert "lin feng" not in lowered
    assert "eldoria" not in lowered
    assert "iron gate" in lowered  # still new


def test_stopwords_and_noise_filtered():
    terms = extract_terms(
        "The But and Then stood there. It was I who saw Chapter Three of the book.",
        existing_glossary=[],
    )
    lowered = {t.casefold() for t in terms}
    for noise in ("the but and then", "it", "i", "chapter", "chapter three"):
        assert noise not in lowered


def test_max_terms_caps_output():
    text = (
        "Alpha Bravo met Charlie Delta, who fought Echo Fox over Golf Hotel "
        "near India Juliet, while Kilo Lima watched Oscar Papa."
    )
    terms = extract_terms(text, existing_glossary=[], max_terms=3)
    assert len(terms) == 3


def test_empty_text_returns_empty():
    assert extract_terms("", existing_glossary=[]) == []
    assert extract_terms("   ", existing_glossary=[]) == []


def test_possessives_are_trimmed():
    terms = extract_terms(
        "The city of Baldric's Keep fell; Baldric's Keep was ancient.",
        existing_glossary=[],
    )
    assert any("baldric" in t.casefold() for t in terms)


# ---------------------------------------------------------------------------
# build_glossary_prompt
# ---------------------------------------------------------------------------


def test_prompt_format_matches_spec():
    glossary = [
        GlossaryTerm(
            id=1, novel_id=1, term="Alice",
            definition="the protagonist", term_type="character",
            first_seen_chapter=1, updated_at="2026-01-01 00:00:00",
        ),
        GlossaryTerm(
            id=2, novel_id=1, term="Eldoria",
            definition="the capital city", term_type="place",
            first_seen_chapter=2, updated_at="2026-01-01 00:00:00",
        ),
    ]
    prompt = build_glossary_prompt(glossary)
    assert prompt.startswith("Known terms for this novel:")
    assert "- Character: Alice — the protagonist" in prompt
    assert "- Place: Eldoria — the capital city" in prompt


def test_prompt_empty_glossary_returns_empty_string():
    assert build_glossary_prompt([]) == ""
    assert build_glossary_prompt([GlossaryTerm(
        id=1, novel_id=1, term="  ", updated_at="x")]) == ""


def test_prompt_without_type_or_definition():
    glossary = [GlossaryTerm(id=3, novel_id=1, term="Wanderer", updated_at="x")]
    prompt = build_glossary_prompt(glossary)
    assert "- Term: Wanderer" in prompt
    assert "—" not in prompt.replace("Wanderer", "")


# ---------------------------------------------------------------------------
# Persistence via the real repository
# ---------------------------------------------------------------------------


def test_update_glossary_persists_new_terms(repo):
    novel = repo.create_novel("https://example.com/novel/gloss", title="Gloss")
    added = update_glossary_from_summary(
        repo, novel.id, 1,
        "Lin Feng fought Vexley near Eldoria while Lin Feng recovered.",
    )
    terms = {t.term.casefold(): t for t in repo.get_glossary(novel.id)}
    assert "lin feng" in terms
    assert terms["lin feng"].first_seen_chapter == 1
    assert len(added) == len(repo.get_glossary(novel.id))


def test_second_update_does_not_duplicate(repo):
    novel = repo.create_novel("https://example.com/novel/gloss2", title="Gloss2")
    text = "Lin Feng fought Vexley near Eldoria."
    update_glossary_from_summary(repo, novel.id, 1, text)
    update_glossary_from_summary(repo, novel.id, 2, text)
    terms = repo.get_glossary(novel.id)
    assert len(terms) == len({t.term.casefold() for t in terms})
    # first_seen keeps the earliest chapter even on re-upsert
    lin = next(t for t in terms if t.term.casefold() == "lin feng")
    assert lin.first_seen_chapter == 1
