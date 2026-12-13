"""Acceptance performance test for SQLite FTS5 search engine.

Acceptance requirement (Phase 6):
"search returns results under 100 ms on a 50k-chapter seeded DB"
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from db.connection import connect, init_db
from db.repository import Repository


@pytest.fixture()
def seeded_50k_repo(tmp_path: Path) -> Repository:
    """Creates a temporary database and seeds 50,000 chapters with FTS5 index."""
    db_file = tmp_path / "seeded_50k.db"
    init_db(db_file)

    conn = connect(db_file)
    try:
        # Create 5 novels
        conn.execute("BEGIN TRANSACTION")
        for i in range(1, 6):
            conn.execute(
                "INSERT INTO novels (id, title, author, source_url) VALUES (?, ?, ?, ?)",
                (i, f"Epic Novel {i}", f"Author {i}", f"https://example.com/novel/{i}"),
            )

        # Seed 50,000 chapters (10,000 per novel)
        # We distribute unique needle keywords across specific chapter ranges
        # e.g. "celestial blade", "crimson phoenix", "astral nexus"
        batch_size = 5000
        chapters_batch = []
        fts_batch = []

        total_chapters = 50000
        for idx in range(1, total_chapters + 1):
            novel_id = ((idx - 1) % 5) + 1
            chap_num = ((idx - 1) // 5) + 1
            title = f"Chapter {chap_num}: The Journey"

            # Inject target search terms in select chapters
            if idx == 12345:
                cleaned = "Under the moonlight, the ancient celestial blade revealed its glowing runes."
                summary = "The hero claims the legendary celestial blade from the altar."
            elif idx == 24680:
                cleaned = "The storm clouds parted as the celestial blade clashed against shadow."
                summary = "A fierce battle ensues where the celestial blade repels the dark legion."
            elif idx == 49999:
                cleaned = "They gathered at the summit where the celestial blade rested eternally."
                summary = "A peaceful epilogue in which the celestial blade becomes a monument."
            elif idx % 500 == 0:
                cleaned = f"Chapter text describing standard cultivation and martial arts journey {idx}."
                summary = f"Summary of events for chapter {chap_num} in novel {novel_id}."
            else:
                cleaned = f"Generic novel narrative paragraph for index {idx} with sword arts and journey."
                summary = f"Summary noting key breakthrough and cultivation progress at step {idx}."

            chapters_batch.append(
                (idx, novel_id, chap_num, title, cleaned, summary, "SCRAPED", "SUMMARIZED")
            )
            fts_batch.append((idx, title, summary, cleaned))

            if len(chapters_batch) >= batch_size:
                conn.executemany(
                    """
                    INSERT INTO chapters (
                        id, novel_id, chapter_index, title, cleaned_text, summary_text,
                        scrape_status, summary_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    chapters_batch,
                )
                conn.executemany(
                    "INSERT INTO chapters_fts (rowid, title, summary_text, cleaned_text) VALUES (?, ?, ?, ?)",
                    fts_batch,
                )
                chapters_batch.clear()
                fts_batch.clear()

        if chapters_batch:
            conn.executemany(
                """
                INSERT INTO chapters (
                    id, novel_id, chapter_index, title, cleaned_text, summary_text,
                    scrape_status, summary_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                chapters_batch,
            )
            conn.executemany(
                "INSERT INTO chapters_fts (rowid, title, summary_text, cleaned_text) VALUES (?, ?, ?, ?)",
                fts_batch,
            )

        # Add notes and highlights into reader_annotations and annotations_fts
        conn.execute(
            """
            INSERT INTO reader_annotations (id, novel_id, chapter_index, kind, mode, excerpt, note)
            VALUES (1, 1, 100, 'highlight', 'original', 'moonlight celestial blade glows brightly', 'Key weapon revealed'),
                   (2, 2, 200, 'note', 'summary', 'note on ancient artifact', 'Must remember the celestial blade connection')
            """
        )
        conn.execute(
            """
            INSERT INTO annotations_fts (rowid, excerpt, note)
            VALUES (1, 'moonlight celestial blade glows brightly', 'Key weapon revealed'),
                   (2, 'note on ancient artifact', 'Must remember the celestial blade connection')
            """
        )

        conn.commit()

        # Optimize FTS index to verify benchmark against production-grade index state
        conn.execute("INSERT INTO chapters_fts(chapters_fts) VALUES('optimize')")
        conn.commit()
    finally:
        conn.close()

    return Repository(db_file)


def test_50k_chapters_fts5_search_latency_under_100ms(seeded_50k_repo: Repository) -> None:
    """Verifies that search across 50,000 chapters returns in under 100 ms."""
    repo = seeded_50k_repo

    # 1. Broad global search across 50,000 chapters
    t0 = time.perf_counter()
    hits = repo.search_chapters("celestial blade", limit=20)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    print(f"\n[FTS5 Perf] Global search 50k chapters: {elapsed_ms:.2f} ms ({len(hits)} hits)")
    assert len(hits) >= 3
    assert elapsed_ms < 100.0, f"Search took {elapsed_ms:.2f} ms, exceeding 100 ms limit"

    # 2. Filtered search: novel filter + chapter range filter
    t1 = time.perf_counter()
    hits_filtered = repo.search_chapters(
        "celestial blade",
        novel_id=1,
        start_chapter=1,
        end_chapter=3000,
        limit=20,
    )
    elapsed_filtered_ms = (time.perf_counter() - t1) * 1000.0
    print(f"[FTS5 Perf] Filtered search: {elapsed_filtered_ms:.2f} ms ({len(hits_filtered)} hits)")
    assert elapsed_filtered_ms < 100.0

    # 3. Summary-only filter
    t2 = time.perf_counter()
    hits_summary = repo.search_chapters(
        "legendary celestial",
        summary_only=True,
        limit=20,
    )
    elapsed_summary_ms = (time.perf_counter() - t2) * 1000.0
    print(f"[FTS5 Perf] Summary-only search: {elapsed_summary_ms:.2f} ms ({len(hits_summary)} hits)")
    assert len(hits_summary) >= 1
    assert elapsed_summary_ms < 100.0

    # 4. Annotation hit returned
    hits_annot = [h for h in hits if h.match_type in ("highlight", "note")]
    assert len(hits_annot) >= 1
    assert any("<mark>" in h.snippet for h in hits)
