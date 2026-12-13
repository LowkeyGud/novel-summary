"""Repository — the single data-access layer for the NovelSummary sidecar.

Design rules (frozen Phase 0 contract):

* ONE short-lived SQLite connection per operation, opened via the
  ``_conn()`` context manager and committed (or rolled back) before close.
  This is safe under FastAPI's threadpool, where sync route handlers run on
  any worker thread: sqlite3 connections must not be shared across threads,
  and WAL mode lets readers proceed while a writer commits.
* Rows are converted to the frozen Pydantic models from
  ``contracts.entities`` via the private ``_row_to_model`` helpers, so
  callers never touch raw ``sqlite3.Row`` objects.
* Timestamps are UTC ``datetime('now')`` TEXT values written by SQLite
  itself, matching the schema defaults.
* Reading-progress methods are intentionally NOT implemented here (not in
  the frozen Phase 0 method list).

One deliberate addition beyond the frozen method list: ``list_settings()``,
required by ``GET /api/settings`` whose response model (``SettingsResponse``)
is the list of ALL settings rows. Flagged in the Phase 0 report as an
additive deviation.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, List, Optional, Sequence, Tuple, Type, TypeVar

from contracts.entities import (
    AutomationStep,
    Chapter,
    Collection,
    ContentMode,
    DeleteNovelResponse,
    Export,
    ExportFormat,
    GlossaryTerm,
    Job,
    JobLog,
    JobLogLevel,
    JobStatus,
    JobWithProgress,
    JobWorkUnit,
    JobWorkUnitState,
    Novel,
    NovelWithProgress,
    OutputMode,
    ProviderHealthRecord,
    ReadingProgress,
    ReaderAnnotation,
    ScrapeStatus,
    SearchResult,
    Setting,
    SummarySections,
    SummaryStatus,
    SummaryVersion,
)

from db.connection import connect

ModelT = TypeVar("ModelT")


class _Unset:
    """Sentinel for "argument omitted" in partial updates (None is a value)."""

    def __repr__(self) -> str:  # pragma: no cover - debugging aid only
        return "UNSET"


_UNSET = _Unset()


# ---------------------------------------------------------------------------
# Durable engine (Phase 3): per-chapter work-unit state machine
# ---------------------------------------------------------------------------
#
# Forward-only. ``done`` and ``skipped`` are terminal — a resumed or
# duplicated step must never undo a completed chapter (that is what makes
# crash recovery exact). ``failed`` may be re-entered only through a
# retry-failed run, which collects FAILED chapters again.
WORK_UNIT_TRANSITIONS: dict[JobWorkUnitState, frozenset[JobWorkUnitState]] = {
    JobWorkUnitState.PENDING: frozenset(
        {
            JobWorkUnitState.SCRAPING,
            JobWorkUnitState.SCRAPED,
            JobWorkUnitState.SUMMARIZING,
            JobWorkUnitState.DONE,
            JobWorkUnitState.SKIPPED,
            JobWorkUnitState.FAILED,
        }
    ),
    JobWorkUnitState.SCRAPING: frozenset(
        {
            JobWorkUnitState.SCRAPED,
            JobWorkUnitState.DONE,
            JobWorkUnitState.FAILED,
            JobWorkUnitState.PENDING,
        }
    ),
    JobWorkUnitState.SCRAPED: frozenset(
        {
            JobWorkUnitState.SUMMARIZING,
            JobWorkUnitState.DONE,
            JobWorkUnitState.FAILED,
            JobWorkUnitState.PENDING,
        }
    ),
    JobWorkUnitState.SUMMARIZING: frozenset(
        {JobWorkUnitState.DONE, JobWorkUnitState.FAILED, JobWorkUnitState.PENDING}
    ),
    JobWorkUnitState.FAILED: frozenset(
        {
            JobWorkUnitState.SCRAPING,
            JobWorkUnitState.SCRAPED,
            JobWorkUnitState.SUMMARIZING,
            JobWorkUnitState.DONE,
            JobWorkUnitState.SKIPPED,
            JobWorkUnitState.PENDING,
        }
    ),
    JobWorkUnitState.DONE: frozenset(),
    JobWorkUnitState.SKIPPED: frozenset(),
}

#: States that mean "a step is in flight" (recovery resets them to pending).
WORK_UNIT_WORKING = frozenset({JobWorkUnitState.SCRAPING, JobWorkUnitState.SUMMARIZING})

#: States that mean "this chapter needs no more work".
WORK_UNIT_TERMINAL = frozenset(
    {JobWorkUnitState.DONE, JobWorkUnitState.FAILED, JobWorkUnitState.SKIPPED}
)


def _initial_unit_state(chapter: Chapter, output_mode: OutputMode) -> JobWorkUnitState:
    """Derive a NEW unit's state from the chapter row (idempotent sync)."""
    if chapter.summary_status == SummaryStatus.SUMMARIZED:
        return JobWorkUnitState.DONE
    if chapter.summary_status == SummaryStatus.SKIPPED:
        if output_mode == OutputMode.ORIGINAL:
            return JobWorkUnitState.SKIPPED
        return (
            JobWorkUnitState.SCRAPED
            if chapter.scrape_status == ScrapeStatus.SCRAPED
            else JobWorkUnitState.PENDING
        )
    if chapter.summary_status == SummaryStatus.FAILED:
        return JobWorkUnitState.FAILED
    if chapter.scrape_status == ScrapeStatus.SCRAPED:
        return (
            JobWorkUnitState.DONE
            if output_mode == OutputMode.ORIGINAL
            else JobWorkUnitState.SCRAPED
        )
    if chapter.scrape_status == ScrapeStatus.FAILED:
        return JobWorkUnitState.FAILED
    return JobWorkUnitState.PENDING


# NOTE: the FTS5 virtual table is intentionally NOT aliased in search SQL so
# that ``chapters_fts MATCH :query``, ``snippet(chapters_fts, 2, ...)`` and
# ``bm25(chapters_fts)`` resolve against the real table name (an alias would
# shadow it).
#
# DEVIATION from the Phase 0 assignment text: the spec sketched
# ``snippet(chapters_fts, 2, '<mark>', '</mark>')``, but SQLite's FTS5
# snippet() takes exactly SIX arguments (the 4-argument auxiliary function is
# highlight()); the 4-arg form fails with "wrong number of arguments to
# function snippet()". We keep the <mark> tags and column index 2
# (cleaned_text) and supply the required ellipsis + token-count arguments.
#
# Phase 2-B: hits carry a bm25 rank (Phase 0 behaviour ordered by novel then
# chapter index only). FTS5's bm25() returns numerically LOWER values for
# BETTER matches (usually negative), so the score is NEGATED on the way out
# — SearchResult.score is "higher is better" — and results are score-ordered
# descending, ties broken by novel then chapter index.
# COALESCE guards the snippet: Optional field — a match that lives only in
# summary_text with a NULL cleaned_text yields a NULL snippet.

def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None

_SEARCH_SQL = """
SELECT c.id            AS chapter_id,
       c.novel_id      AS novel_id,
       c.chapter_index AS chapter_index,
       c.title         AS chapter_title,
       COALESCE(n.title, '') AS novel_title,
       COALESCE(snippet(chapters_fts, -1, '<mark>', '</mark>', '...', 16), '') AS snippet,
       -bm25(chapters_fts) AS score,
       'chapter'       AS match_type,
       NULL            AS annotation_id
  FROM chapters c
  JOIN chapters_fts ON chapters_fts.rowid = c.id
  LEFT JOIN novels n ON n.id = c.novel_id
 WHERE chapters_fts MATCH :query
   AND (:novel_id IS NULL OR c.novel_id = :novel_id)
   AND (:start_chapter IS NULL OR c.chapter_index >= :start_chapter)
   AND (:end_chapter IS NULL OR c.chapter_index <= :end_chapter)
 ORDER BY score DESC, c.novel_id, c.chapter_index
 LIMIT :limit
"""

_SEARCH_UNION_SQL = """
SELECT * FROM (
    SELECT c.id            AS chapter_id,
           c.novel_id      AS novel_id,
           c.chapter_index AS chapter_index,
           c.title         AS chapter_title,
           COALESCE(n.title, '') AS novel_title,
           COALESCE(snippet(chapters_fts, -1, '<mark>', '</mark>', '...', 16), '') AS snippet,
           -bm25(chapters_fts) AS score,
           'chapter'       AS match_type,
           NULL            AS annotation_id
      FROM chapters c
      JOIN chapters_fts ON chapters_fts.rowid = c.id
      LEFT JOIN novels n ON n.id = c.novel_id
     WHERE chapters_fts MATCH :query
       AND (:novel_id IS NULL OR c.novel_id = :novel_id)
       AND (:start_chapter IS NULL OR c.chapter_index >= :start_chapter)
       AND (:end_chapter IS NULL OR c.chapter_index <= :end_chapter)

    UNION ALL

    SELECT COALESCE(c.id, 0) AS chapter_id,
           a.novel_id      AS novel_id,
           a.chapter_index AS chapter_index,
           c.title         AS chapter_title,
           COALESCE(n.title, '') AS novel_title,
           COALESCE(snippet(annotations_fts, -1, '<mark>', '</mark>', '...', 16), '') AS snippet,
           -bm25(annotations_fts) AS score,
           a.kind          AS match_type,
           a.id            AS annotation_id
      FROM reader_annotations a
      JOIN annotations_fts ON annotations_fts.rowid = a.id
      LEFT JOIN novels n ON n.id = a.novel_id
      LEFT JOIN chapters c ON c.novel_id = a.novel_id AND c.chapter_index = a.chapter_index
     WHERE annotations_fts MATCH :query
       AND (:novel_id IS NULL OR a.novel_id = :novel_id)
       AND (:start_chapter IS NULL OR a.chapter_index >= :start_chapter)
       AND (:end_chapter IS NULL OR a.chapter_index <= :end_chapter)
)
ORDER BY score DESC, novel_id, chapter_index
LIMIT :limit
"""


class Repository:
    """All reads/writes against the NovelSummary SQLite database."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)

    # ------------------------------------------------------------------
    # Connection / row-mapping plumbing
    # ------------------------------------------------------------------

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        """One short-lived connection per operation; commit before close."""
        conn = connect(self.db_path)
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _row_to_model(row: Optional[sqlite3.Row], model: Type[ModelT]) -> Optional[ModelT]:
        """Convert a ``sqlite3.Row`` into a frozen entities model (or None)."""
        if row is None:
            return None
        data = dict(row)
        if "config_snapshot" in data and isinstance(data["config_snapshot"], str):
            try:
                data["config_snapshot"] = json.loads(data["config_snapshot"])
            except Exception:
                data["config_snapshot"] = None
        return model.model_validate(data)

    @staticmethod
    def _rows_to_models(rows, model: Type[ModelT]) -> List[ModelT]:
        out: List[ModelT] = []
        for row in rows:
            m = Repository._row_to_model(row, model)
            if m is not None:
                out.append(m)
        return out

    def _fetch_by_id(self, conn: sqlite3.Connection, table: str, row_id: int) -> Optional[sqlite3.Row]:
        # Table names are hardcoded literals at every call site; row_id is
        # always a bound parameter, so no injection surface exists here.
        return conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()

    # ------------------------------------------------------------------
    # Novels
    # ------------------------------------------------------------------

    def create_novel(
        self,
        source_url: str,
        title: Optional[str] = None,
        author: Optional[str] = None,
        language: str = "en",
    ) -> Novel:
        """Insert a novel; title falls back to the source URL.

        Raises ``sqlite3.IntegrityError`` when ``source_url`` already exists
        (UNIQUE constraint) — callers map that to HTTP 409.
        """
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO novels (title, author, source_url, language) VALUES (?, ?, ?, ?)",
                (title if title is not None else source_url, author, source_url, language),
            )
            row = self._fetch_by_id(conn, "novels", int(cur.lastrowid))
        novel = self._row_to_model(row, Novel)
        assert novel is not None  # just inserted
        return novel

    def get_novel(self, novel_id: int) -> Optional[Novel]:
        with self._conn() as conn:
            row = self._fetch_by_id(conn, "novels", novel_id)
        return self._row_to_model(row, Novel)

    def update_novel(
        self,
        novel_id: int,
        *,
        title: object = _UNSET,
        author: object = _UNSET,
        cover_path: object = _UNSET,
        status: object = _UNSET,
        sort_order: object = _UNSET,
        tags: object = _UNSET,
        collection_ids: object = _UNSET,
    ) -> Optional[Novel]:
        """Partially update a novel's editable fields (PATCH /api/novels/{id}).

        Supports title, author, cover_path, status, sort_order, tags, collections.
        """
        import json

        assignments: List[str] = []
        values: List[object] = []
        for column, value in (
            ("title", title),
            ("author", author),
            ("cover_path", cover_path),
            ("status", status),
            ("sort_order", sort_order),
        ):
            if value is _UNSET:
                continue
            assignments.append(f"{column} = ?")
            values.append(value)

        if tags is not _UNSET:
            tags_json = json.dumps(tags if isinstance(tags, list) else [])
            assignments.append("tags = ?")
            values.append(tags_json)

        with self._conn() as conn:
            if assignments:
                assignments.append("updated_at = datetime('now')")
                values.append(novel_id)
                cur = conn.execute(
                    f"UPDATE novels SET {', '.join(assignments)} WHERE id = ?",  # noqa: S608 — fixed column whitelist
                    tuple(values),
                )
                if cur.rowcount == 0:
                    return None

            if collection_ids is not _UNSET and _table_exists(conn, "novel_collections"):
                conn.execute("DELETE FROM novel_collections WHERE novel_id = ?", (novel_id,))
                if isinstance(collection_ids, list):
                    for cid in collection_ids:
                        conn.execute(
                            "INSERT OR IGNORE INTO novel_collections (novel_id, collection_id) VALUES (?, ?)",
                            (novel_id, int(cid)),
                        )

            row = self._fetch_by_id(conn, "novels", novel_id)
        return self._row_to_model(row, Novel)

    def list_novels(self) -> List[NovelWithProgress]:
        """Library view: every novel with chapter progress aggregates and reading position.

        Supports Phase 6 library metadata: status, tags, shelves, drag-reorder,
        and last read chapter progress for the Continue Reading shelf.
        """
        sql = """
        SELECT n.*,
               COALESCE(agg.total_chapters, 0)      AS total_chapters,
               COALESCE(agg.summarized_chapters, 0) AS summarized_chapters,
               COALESCE(agg.failed_chapters, 0)     AS failed_chapters,
               lp.chapter_index                     AS last_read_chapter_index,
               lp.updated_at                        AS last_read_at
          FROM novels n
          LEFT JOIN (
                SELECT novel_id,
                       COUNT(*) AS total_chapters,
                       SUM(CASE WHEN summary_status = 'SUMMARIZED' THEN 1 ELSE 0 END) AS summarized_chapters,
                       SUM(CASE WHEN summary_status = 'FAILED' OR scrape_status = 'FAILED'
                                THEN 1 ELSE 0 END) AS failed_chapters
                  FROM chapters
              GROUP BY novel_id
            ) AS agg ON agg.novel_id = n.id
          LEFT JOIN (
                SELECT novel_id, chapter_index, updated_at
                  FROM reading_progress
                 WHERE (novel_id, updated_at) IN (
                     SELECT novel_id, MAX(updated_at)
                       FROM reading_progress
                      GROUP BY novel_id
                 )
            ) AS lp ON lp.novel_id = n.id
         ORDER BY n.sort_order ASC, n.created_at DESC, n.id DESC
        """
        with self._conn() as conn:
            rows = conn.execute(sql).fetchall()
            col_map: dict[int, list[int]] = {}
            if _table_exists(conn, "novel_collections"):
                c_rows = conn.execute(
                    "SELECT novel_id, collection_id FROM novel_collections"
                ).fetchall()
                for r in c_rows:
                    col_map.setdefault(int(r["novel_id"]), []).append(int(r["collection_id"]))

        models: List[NovelWithProgress] = []
        for row in rows:
            d = dict(row)
            nid = int(d["id"])
            d["collections"] = col_map.get(nid, [])
            models.append(NovelWithProgress.model_validate(d))
        return models

    def delete_novel(self, novel_id: int) -> DeleteNovelResponse:
        """Delete a novel and EVERY dependent row in ONE transaction
        (Phase 4-B, DELETE /api/novels/{id}).

        Deletion order honours the frozen schema's foreign keys (no ON
        DELETE CASCADE there, so dependents go first): the novel's exports
        and job_logs (via its jobs), the jobs, the chapters (the
        ``chapters_fts_ad`` trigger keeps the FTS5 search index in step),
        glossary terms and reading-progress rows — then the novel itself.
        Returns the per-table removed-row counts; ``ValueError`` when the
        novel does not exist.

        Callers must refuse while the novel still has non-terminal jobs
        (see :meth:`has_active_jobs`) — otherwise a queued/resumable job
        would dangle and its runner would fail on the missing novel.
        Export FILES on disk are intentionally NOT touched here: the rows
        go away, and the file-serving layer reports ``exists=false`` for
        artifacts whose row is gone.
        """
        with self._conn() as conn:
            if self._fetch_by_id(conn, "novels", novel_id) is None:
                raise ValueError(f"novel {novel_id} not found")
            job_ids = [
                row["id"]
                for row in conn.execute("SELECT id FROM jobs WHERE novel_id = ?", (novel_id,)).fetchall()
            ]
            counts = {"exports": 0, "job_logs": 0, "reader_annotations": 0}
            if job_ids:
                placeholders = ",".join("?" for _ in job_ids)
                has_steps = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'automation_steps'"
                ).fetchone()
                if has_steps:
                    conn.execute(
                        f"DELETE FROM automation_steps WHERE job_id IN ({placeholders})",
                        job_ids,
                    )
                counts["exports"] = conn.execute(
                    f"DELETE FROM exports WHERE job_id IN ({placeholders})", job_ids
                ).rowcount
                counts["job_logs"] = conn.execute(
                    f"DELETE FROM job_logs WHERE job_id IN ({placeholders})", job_ids
                ).rowcount
            has_units = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'job_chapters'"
            ).fetchone()
            if has_units and job_ids:
                placeholders = ",".join("?" for _ in job_ids)
                counts["job_units"] = conn.execute(
                    f"DELETE FROM job_chapters WHERE job_id IN ({placeholders})", job_ids
                ).rowcount
            counts["jobs"] = conn.execute(
                "DELETE FROM jobs WHERE novel_id = ?", (novel_id,)
            ).rowcount
            has_versions = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'summary_versions'"
            ).fetchone()
            if has_versions:
                counts["summary_versions"] = conn.execute(
                    "DELETE FROM summary_versions WHERE novel_id = ?", (novel_id,)
                ).rowcount
            counts["chapters"] = conn.execute(
                "DELETE FROM chapters WHERE novel_id = ?", (novel_id,)
            ).rowcount
            counts["glossary_terms"] = conn.execute(
                "DELETE FROM glossary WHERE novel_id = ?", (novel_id,)
            ).rowcount
            counts["reading_progress"] = conn.execute(
                "DELETE FROM reading_progress WHERE novel_id = ?", (novel_id,)
            ).rowcount
            counts["reader_annotations"] = conn.execute(
                "DELETE FROM reader_annotations WHERE novel_id = ?", (novel_id,)
            ).rowcount
            counts["novels"] = conn.execute(
                "DELETE FROM novels WHERE id = ?", (novel_id,)
            ).rowcount
        assert counts["novels"] == 1  # existence checked inside the transaction
        return DeleteNovelResponse(
            novel_id=novel_id,
            chapters=counts["chapters"],
            jobs=counts["jobs"],
            job_logs=counts["job_logs"],
            exports=counts["exports"],
            glossary_terms=counts["glossary_terms"],
            reading_progress=counts["reading_progress"],
            reader_annotations=counts["reader_annotations"],
        )

    def has_any_active_jobs(self) -> bool:
        """True while ANY job anywhere is non-terminal.

        Provider switching (presets) uses this: a running job read its config
        at start, and applying a different preset mid-run would produce a
        mixed-methodology run that is impossible to diagnose.
        """
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM jobs
                 WHERE status IN ('QUEUED', 'SCRAPING', 'SUMMARIZING', 'EXPORTING',
                                  'PAUSED')
                 LIMIT 1
                """
            ).fetchone()
        return row is not None

    def has_active_jobs(self, novel_id: int) -> bool:
        """True while any job of the novel is non-terminal (Phase 4-B).

        Non-terminal = QUEUED/SCRAPING/SUMMARIZING/EXPORTING/PAUSED —
        anything a runner could still pick up or resume. DELETE
        /api/novels/{id} refuses (409) while this holds: after the cascade
        those jobs would dangle with no novel to work on.
        """
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT 1
                  FROM jobs
                 WHERE novel_id = ?
                   AND status IN ('QUEUED', 'SCRAPING', 'SUMMARIZING', 'EXPORTING',
                                  'PAUSED', 'INTERRUPTED')
                 LIMIT 1
                """,
                (novel_id,),
            ).fetchone()
        return row is not None

    # ------------------------------------------------------------------
    # Chapters
    # ------------------------------------------------------------------

    def get_chapters(
        self,
        novel_id: int,
        start: Optional[int] = None,
        end: Optional[int] = None,
    ) -> List[Chapter]:
        """Chapters of a novel ordered by ``chapter_index``, optionally
        filtered to the inclusive ``[start, end]`` index range."""
        sql = "SELECT * FROM chapters WHERE novel_id = ?"
        params: List[object] = [novel_id]
        if start is not None:
            sql += " AND chapter_index >= ?"
            params.append(start)
        if end is not None:
            sql += " AND chapter_index <= ?"
            params.append(end)
        sql += " ORDER BY chapter_index"
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return self._rows_to_models(rows, Chapter)

    def iter_export_chapters(
        self,
        novel_id: int,
        start: Optional[int] = None,
        end: Optional[int] = None,
        content_mode: ContentMode = ContentMode.SUMMARY,
        include_highlights: bool = False,
        include_notes: bool = False,
    ) -> Iterator[Any]:
        """Stream chapters of a novel one-by-one from SQLite cursor.

        Guarantees O(1) memory overhead even for 2000+ chapters.
        """
        from exporter import ExportChapter

        sql = (
            "SELECT chapter_index, title, summary_text, cleaned_text, summary_html, volume, summary_status "
            "FROM chapters WHERE novel_id = ?"
        )
        params: List[object] = [novel_id]
        if start is not None:
            sql += " AND chapter_index >= ?"
            params.append(start)
        if end is not None:
            sql += " AND chapter_index <= ?"
            params.append(end)
        sql += " ORDER BY chapter_index ASC"

        with self._conn() as conn:
            cursor = conn.execute(sql, params)
            while True:
                rows = cursor.fetchmany(100)
                if not rows:
                    break
                for row in rows:
                    idx = row["chapter_index"]
                    title = row["title"]
                    vol = row["volume"]
                    summary = row["summary_text"] or ""
                    cleaned = row["cleaned_text"] or ""
                    summary_html = row["summary_html"]

                    if content_mode == ContentMode.SUMMARY:
                        body = summary
                        body_html = summary_html
                    elif content_mode == ContentMode.ORIGINAL:
                        body = cleaned
                        body_html = None
                    elif content_mode == ContentMode.BOTH:
                        body = f"--- SUMMARY ---\n{summary}\n\n--- ORIGINAL ---\n{cleaned}"
                        body_html = summary_html
                    else:
                        body = summary or cleaned
                        body_html = summary_html

                    if not body.strip():
                        continue

                    annotations = None
                    if include_highlights or include_notes:
                        annots = self.list_reader_annotations(novel_id, idx)
                        filtered = [
                            a
                            for a in annots
                            if (include_highlights and getattr(a, "kind", None) == "highlight")
                            or (include_notes and getattr(a, "kind", None) == "note")
                        ]
                        if filtered:
                            annotations = filtered

                    yield ExportChapter(
                        index=idx,
                        title=title,
                        body=body,
                        body_html=body_html,
                        volume=vol,
                        annotations=annotations,
                        summary=summary if content_mode == ContentMode.BOTH else None,
                        original=cleaned if content_mode == ContentMode.BOTH else None,
                    )

    def upsert_chapter(
        self,
        novel_id: int,
        chapter_index: int,
        title: Optional[str] = None,
        source_url: Optional[str] = None,
        raw_html_path: Optional[str] = None,
        cleaned_text: Optional[str] = None,
        word_count: Optional[int] = None,
        volume: Optional[str] = None,
        toc_changed: Optional[bool] = None,
        quality_flag: Optional[str] = None,
    ) -> Chapter:
        """Insert a chapter, or merge fields into the existing row.

        ``ON CONFLICT ... DO UPDATE`` assigns each optional field
        ``COALESCE(excluded.x, chapters.x)``: a NULL argument preserves the
        stored non-null value, a non-NULL argument overwrites it. The FTS5
        sync trigger (``chapters_fts_au``) fires for updated rows, keeping
        the search index in sync.
        """
        toc_changed_int = (1 if toc_changed else 0) if toc_changed is not None else None
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO chapters
                    (novel_id, chapter_index, title, source_url, raw_html_path,
                     cleaned_text, word_count, volume, toc_changed, quality_flag)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, 0), ?)
                ON CONFLICT(novel_id, chapter_index) DO UPDATE SET
                    title         = COALESCE(excluded.title, chapters.title),
                    source_url    = COALESCE(excluded.source_url, chapters.source_url),
                    raw_html_path = COALESCE(excluded.raw_html_path, chapters.raw_html_path),
                    cleaned_text  = COALESCE(excluded.cleaned_text, chapters.cleaned_text),
                    word_count    = COALESCE(excluded.word_count, chapters.word_count),
                    volume        = COALESCE(excluded.volume, chapters.volume),
                    toc_changed   = COALESCE(?, chapters.toc_changed),
                    quality_flag  = COALESCE(excluded.quality_flag, chapters.quality_flag)
                """,
                (
                    novel_id,
                    chapter_index,
                    title,
                    source_url,
                    raw_html_path,
                    cleaned_text,
                    word_count,
                    volume,
                    toc_changed_int,
                    quality_flag,
                    toc_changed_int,
                ),
            )
            row = conn.execute(
                "SELECT * FROM chapters WHERE novel_id = ? AND chapter_index = ?",
                (novel_id, chapter_index),
            ).fetchone()
        chapter = self._row_to_model(row, Chapter)
        assert chapter is not None  # just upserted
        return chapter

    def update_chapter_quality(
        self,
        novel_id: int,
        chapter_index: int,
        quality_flag: Optional[str],
    ) -> Chapter:
        """Plain-SET ``chapters.quality_flag`` (None clears stale flags)."""
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE chapters
                   SET quality_flag = ?
                 WHERE novel_id = ? AND chapter_index = ?
                """,
                (quality_flag, novel_id, chapter_index),
            )
            row = conn.execute(
                "SELECT * FROM chapters WHERE novel_id = ? AND chapter_index = ?",
                (novel_id, chapter_index),
            ).fetchone()
        chapter = self._row_to_model(row, Chapter)
        if chapter is None:
            raise ValueError(f"chapter {chapter_index} of novel {novel_id} not found")
        return chapter

    def update_chapter_toc_entry(
        self,
        novel_id: int,
        chapter_index: int,
        *,
        title: object = _UNSET,
        source_url: object = _UNSET,
        volume: object = _UNSET,
        toc_changed: object = _UNSET,
    ) -> Chapter:
        """Update TOC metadata on an existing chapter row."""
        assignments: List[str] = []
        values: List[object] = []
        if title is not _UNSET:
            assignments.append("title = ?")
            values.append(title)
        if source_url is not _UNSET:
            assignments.append("source_url = ?")
            values.append(source_url)
        if volume is not _UNSET:
            assignments.append("volume = ?")
            values.append(volume)
        if toc_changed is not _UNSET:
            assignments.append("toc_changed = ?")
            values.append(1 if toc_changed else 0)
        if not assignments:
            found = self.get_chapter(novel_id, chapter_index)
            if found is None:
                raise ValueError(f"chapter {chapter_index} of novel {novel_id} not found")
            return found
        values.extend([novel_id, chapter_index])
        with self._conn() as conn:
            conn.execute(
                f"UPDATE chapters SET {', '.join(assignments)} WHERE novel_id = ? AND chapter_index = ?",  # noqa: S608
                tuple(values),
            )
            row = conn.execute(
                "SELECT * FROM chapters WHERE novel_id = ? AND chapter_index = ?",
                (novel_id, chapter_index),
            ).fetchone()
        chapter = self._row_to_model(row, Chapter)
        if chapter is None:
            raise ValueError(f"chapter {chapter_index} of novel {novel_id} not found")
        return chapter

    def set_novel_check_result(
        self,
        novel_id: int,
        *,
        new_chapters_count: int,
        checked_at: str,
    ) -> None:
        """Record the latest TOC update-check count and timestamp."""
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE novels
                   SET new_chapters_count = ?,
                       last_checked_at = ?,
                       updated_at = datetime('now')
                 WHERE id = ?
                """,
                (max(0, int(new_chapters_count)), checked_at, novel_id),
            )

    def ack_new_chapters(self, novel_id: int) -> bool:
        """Clear ``new_chapters_count`` (and ``toc_changed``) for a novel."""
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE novels SET new_chapters_count = 0 WHERE id = ?",
                (novel_id,),
            )
            conn.execute(
                "UPDATE chapters SET toc_changed = 0 WHERE novel_id = ? AND toc_changed != 0",
                (novel_id,),
            )
        return cur.rowcount > 0

    def update_chapter_scrape_status(
        self,
        novel_id: int,
        chapter_index: int,
        status: ScrapeStatus,
        error_code: Optional[str] = None,
        error_message: Optional[str] = None,
    ) -> Chapter:
        """Set the scrape outcome for one chapter.

        Plain SET (not COALESCE): a status transition overwrites the previous
        state, so marking a chapter SCRAPED after a FAILED attempt also
        clears the stale error fields. Raises ``ValueError`` when the chapter
        row does not exist.
        """
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE chapters
                   SET scrape_status = ?, error_code = ?, error_message = ?
                 WHERE novel_id = ? AND chapter_index = ?
                """,
                (status.value, error_code, error_message, novel_id, chapter_index),
            )
            row = conn.execute(
                "SELECT * FROM chapters WHERE novel_id = ? AND chapter_index = ?",
                (novel_id, chapter_index),
            ).fetchone()
        chapter = self._row_to_model(row, Chapter)
        if chapter is None:
            raise ValueError(
                f"chapter {chapter_index} of novel {novel_id} not found; "
                "create it with upsert_chapter() first"
            )
        return chapter

    def update_chapter_summary(
        self,
        novel_id: int,
        chapter_index: int,
        summary_text: str,
        status: SummaryStatus = SummaryStatus.SUMMARIZED,
        error_code: Optional[str] = None,
        error_message: Optional[str] = None,
        summary_html: Optional[str] = None,
    ) -> Chapter:
        """Store a summary result (or a summary failure) for one chapter.

        Always stamps ``summarized_at = datetime('now')`` and overwrites
        ``error_code``/``error_message``. ``summary_html`` (schema v2,
        additive) is the sanitized rich HTML of the response — a plain
        overwrite like ``summary_text``: pass "" on failure paths to clear a
        stale value. NOTE: ``None`` is stored as NULL (it does NOT leave
        the column unset) — failure paths that must preserve prior HTML
        pass it explicitly. The ``chapters_fts_au`` trigger
        updates the FTS5 index in the same statement, so ``search_chapters``
        sees the new summary text immediately after this call commits.
        Raises ``ValueError`` when the chapter row does not exist.
        """
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE chapters
                   SET summary_text   = ?,
                       summary_html   = ?,
                       summary_status = ?,
                       error_code     = ?,
                       error_message  = ?,
                       summarized_at  = datetime('now')
                 WHERE novel_id = ? AND chapter_index = ?
                """,
                (summary_text, summary_html, status.value, error_code, error_message, novel_id, chapter_index),
            )
            row = conn.execute(
                "SELECT * FROM chapters WHERE novel_id = ? AND chapter_index = ?",
                (novel_id, chapter_index),
            ).fetchone()
        chapter = self._row_to_model(row, Chapter)
        if chapter is None:
            raise ValueError(
                f"chapter {chapter_index} of novel {novel_id} not found; "
                "create it with upsert_chapter() first"
            )
        return chapter

    # ------------------------------------------------------------------
    # Jobs
    # ------------------------------------------------------------------

    def create_job(
        self,
        novel_id: int,
        start_chapter_index: int,
        end_chapter_index: int,
        output_mode: OutputMode,
        origin: str = "job",
        prompt_preset: Optional[str] = None,
        config_snapshot: Optional[Any] = None,
    ) -> Job:
        """Insert a job; ``status`` defaults to QUEUED via the schema.

        ``origin`` is 'job' for the Create-Job flow and 'reader' for a
        single-chapter refresh started from the reader (the runner skips the
        export phase for those).
        """
        snapshot_json = (
            config_snapshot.model_dump_json()
            if hasattr(config_snapshot, "model_dump_json")
            else (json.dumps(config_snapshot) if isinstance(config_snapshot, dict) else config_snapshot)
        )
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO jobs (novel_id, start_chapter_index, end_chapter_index,
                                  output_mode, origin, prompt_preset, config_snapshot)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    novel_id,
                    start_chapter_index,
                    end_chapter_index,
                    output_mode.value,
                    origin,
                    prompt_preset,
                    snapshot_json,
                ),
            )
            row = self._fetch_by_id(conn, "jobs", int(cur.lastrowid))
        job = self._row_to_model(row, Job)
        assert job is not None  # just inserted
        return job

    def get_job(self, job_id: int) -> Optional[Job]:
        with self._conn() as conn:
            row = self._fetch_by_id(conn, "jobs", job_id)
        return self._row_to_model(row, Job)

    def clear_finished_jobs(self) -> int:
        """Delete all terminal jobs (DONE, FAILED, CANCELLED) and their child rows."""
        with self._conn() as conn:
            job_ids = [
                int(r["id"])
                for r in conn.execute(
                    "SELECT id FROM jobs WHERE status IN ('DONE', 'FAILED', 'CANCELLED')"
                ).fetchall()
            ]
            if not job_ids:
                return 0
            placeholders = ",".join("?" for _ in job_ids)
            for table in ("automation_steps", "exports", "job_logs", "job_chapters"):
                has_table = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                    (table,),
                ).fetchone()
                if has_table:
                    conn.execute(
                        f"DELETE FROM {table} WHERE job_id IN ({placeholders})",
                        job_ids,
                    )
            return conn.execute(
                f"DELETE FROM jobs WHERE id IN ({placeholders})",
                job_ids,
            ).rowcount

    def list_jobs(self) -> List[JobWithProgress]:
        """Queue view: jobs newest first with live progress counters.

        ``chapters_total`` is the requested range size (``end - start + 1``);
        ``chapters_done`` counts chapters with ``summary_status = 'SUMMARIZED'``
        inside that range.
        """
        sql = """
        SELECT j.*,
               n.title AS novel_title,
               (j.end_chapter_index - j.start_chapter_index + 1) AS chapters_total,
               (SELECT COUNT(*)
                  FROM chapters c
                 WHERE c.novel_id = j.novel_id
                   AND c.chapter_index BETWEEN j.start_chapter_index AND j.end_chapter_index
                   AND c.summary_status = 'SUMMARIZED') AS chapters_done,
               (SELECT COUNT(*)
                  FROM job_chapters u
                 WHERE u.job_id = j.id AND u.state IN ('done', 'failed', 'skipped'))
                 AS units_done,
               (SELECT COUNT(*)
                  FROM job_chapters u
                 WHERE u.job_id = j.id) AS units_total
          FROM jobs j
          LEFT JOIN novels n ON n.id = j.novel_id
         ORDER BY j.id DESC
        """
        with self._conn() as conn:
            rows = conn.execute(sql).fetchall()
        return self._rows_to_models(rows, JobWithProgress)

    def update_job_status(
        self,
        job_id: int,
        status: JobStatus,
        current_chapter_index: Optional[int] = None,
        current_phase: Optional[str] = None,
        error_message: Optional[str] = None,
    ) -> Job:
        """Transition a job, with COALESCE semantics for the optional fields.

        ``None`` arguments preserve the stored value, so the runner writes
        only what changed on each step. ``updated_at`` is always refreshed.
        NOTE: COALESCE means fields cannot be cleared back to NULL through
        this method (by contract, see contracts/job-state-machine.md).
        Raises ``ValueError`` when the job does not exist.
        """
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE jobs
                   SET status                = COALESCE(?, status),
                       current_chapter_index = COALESCE(?, current_chapter_index),
                       current_phase         = COALESCE(?, current_phase),
                       error_message         = COALESCE(?, error_message),
                       updated_at            = datetime('now')
                 WHERE id = ?
                """,
                (
                    status.value,
                    current_chapter_index,
                    current_phase,
                    error_message,
                    job_id,
                ),
            )
            row = self._fetch_by_id(conn, "jobs", job_id)
        job = self._row_to_model(row, Job)
        if job is None:
            raise ValueError(f"job {job_id} not found")
        return job

    def transition(
        self,
        job_id: int,
        from_states: Sequence[JobStatus],
        to_state: JobStatus,
        *,
        reason: Optional[str] = None,
        current_phase: Optional[str] = None,
        current_chapter_index: Optional[int] = None,
        error_message: Optional[str] = None,
    ) -> Job:
        """Centralized compare-and-set job state transition.

        Runs in a single SQL transaction: ``UPDATE jobs SET ... WHERE id = ? AND status IN (...)``.
        Raises ``ValueError`` if the job does not exist or its current status is not in ``from_states``.
        """
        if not from_states:
            raise ValueError("from_states must not be empty")
        placeholders = ",".join("?" for _ in from_states)
        from_vals = [s.value for s in from_states]
        with self._conn() as conn:
            cur = conn.execute(
                f"""
                UPDATE jobs
                   SET status                = ?,
                       current_chapter_index = COALESCE(?, current_chapter_index),
                       current_phase         = COALESCE(?, current_phase),
                       error_message         = COALESCE(?, error_message),
                       updated_at            = datetime('now')
                 WHERE id = ?
                   AND status IN ({placeholders})
                """,
                (
                    to_state.value,
                    current_chapter_index,
                    current_phase,
                    error_message,
                    job_id,
                    *from_vals,
                ),
            )
            if cur.rowcount == 0:
                existing = self._fetch_by_id(conn, "jobs", job_id)
                if existing is None:
                    raise ValueError(f"job {job_id} not found")
                raise ValueError(
                    f"illegal transition for job {job_id}: {existing['status']} -> {to_state.value}"
                    + (f" ({reason})" if reason else "")
                )
            if reason:
                conn.execute(
                    "INSERT INTO job_logs (job_id, level, message) VALUES (?, ?, ?)",
                    (job_id, JobLogLevel.INFO.value, f"transition -> {to_state.value}: {reason}"),
                )
            row = self._fetch_by_id(conn, "jobs", job_id)
        job = self._row_to_model(row, Job)
        assert job is not None
        return job

    def record_summary_attempt(
        self,
        *,
        job_id: int,
        chapter_id: int,
        provider: str,
        lane: Optional[int] = None,
        profile_hash: Optional[str] = None,
        prompt_hash: Optional[str] = None,
        response_length: int = 0,
        validator_verdict: Optional[str] = None,
        error_code: Optional[str] = None,
        duration_ms: int = 0,
        retry_index: int = 0,
        browser_trace_pointer: Optional[str] = None,
    ) -> int:
        """Insert a row into ``summary_attempts`` and return its id."""
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO summary_attempts (
                    job_id, chapter_id, lane, provider, profile_hash, prompt_hash,
                    response_length, validator_verdict, error_code, duration_ms,
                    retry_index, browser_trace_pointer
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    chapter_id,
                    lane,
                    provider,
                    profile_hash,
                    prompt_hash,
                    response_length,
                    validator_verdict,
                    error_code,
                    duration_ms,
                    retry_index,
                    browser_trace_pointer,
                ),
            )
            return int(cur.lastrowid)

    def list_summary_attempts(
        self, job_id: int, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        """Return paged ``summary_attempts`` rows for ``job_id`` plus total count."""
        with self._conn() as conn:
            total = int(
                conn.execute(
                    "SELECT COUNT(*) FROM summary_attempts WHERE job_id = ?",
                    (job_id,),
                ).fetchone()[0]
            )
            rows = conn.execute(
                """
                SELECT id, job_id, chapter_id, lane, provider, profile_hash, prompt_hash,
                       response_length, validator_verdict, error_code, duration_ms,
                       retry_index, browser_trace_pointer, created_at
                  FROM summary_attempts
                 WHERE job_id = ?
                 ORDER BY id ASC
                 LIMIT ? OFFSET ?
                """,
                (job_id, limit, offset),
            ).fetchall()
        return [dict(r) for r in rows], total

    def claim_work_unit(
        self, job_id: int, chapter_index: int, lane_id: int, *, lease_seconds: int = 120
    ) -> bool:
        """Atomically claim a pending work unit for ``lane_id`` with a lease."""
        with self._conn() as conn:
            cur = conn.execute(
                """
                UPDATE job_chapters
                   SET state = 'claimed',
                       claimed_by_lane = ?,
                       claim_expires_at = datetime('now', ?),
                       updated_at = datetime('now')
                 WHERE job_id = ?
                   AND chapter_index = ?
                   AND state = 'pending'
                """,
                (lane_id, f"{int(lease_seconds):+d} seconds", job_id, chapter_index),
            )
            return cur.rowcount > 0

    def release_expired_work_unit_leases(self, job_id: Optional[int] = None) -> int:
        """Return expired 'claimed' work units back to 'pending' (watchdog)."""
        with self._conn() as conn:
            if job_id is not None:
                cur = conn.execute(
                    """
                    UPDATE job_chapters
                       SET state = 'pending',
                           claimed_by_lane = NULL,
                           claim_expires_at = NULL,
                           updated_at = datetime('now')
                     WHERE job_id = ?
                       AND state = 'claimed'
                       AND claim_expires_at IS NOT NULL
                       AND claim_expires_at <= datetime('now')
                    """,
                    (job_id,),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE job_chapters
                       SET state = 'pending',
                           claimed_by_lane = NULL,
                           claim_expires_at = NULL,
                           updated_at = datetime('now')
                     WHERE state = 'claimed'
                       AND claim_expires_at IS NOT NULL
                       AND claim_expires_at <= datetime('now')
                    """
                )
            return int(cur.rowcount)

    # ------------------------------------------------------------------
    # Durable engine (Phase 3, additive) — job flags + per-chapter units
    # ------------------------------------------------------------------

    def set_job_priority(self, job_id: int, priority: int) -> Optional[Job]:
        """Write ``jobs.priority`` (plain SET — 0 is a real value)."""
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE jobs SET priority = ?, updated_at = datetime('now') WHERE id = ?",
                (int(priority), job_id),
            )
            if cur.rowcount == 0:
                return None
            row = self._fetch_by_id(conn, "jobs", job_id)
        return self._row_to_model(row, Job)

    def set_job_run_when_away(self, job_id: int, enabled: bool) -> Optional[Job]:
        """Write ``jobs.run_when_away`` (plain SET)."""
        with self._conn() as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                   SET run_when_away = ?, updated_at = datetime('now')
                 WHERE id = ?
                """,
                (1 if enabled else 0, job_id),
            )
            if cur.rowcount == 0:
                return None
            row = self._fetch_by_id(conn, "jobs", job_id)
        return self._row_to_model(row, Job)

    def set_job_resume_after(self, job_id: int, resume_after: Optional[str]) -> None:
        """Write ``jobs.resume_after``; None clears it (plain SET, not COALESCE)."""
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE jobs
                   SET resume_after = ?, updated_at = datetime('now')
                 WHERE id = ?
                """,
                (resume_after, job_id),
            )

    def list_queued_jobs(self) -> List[Job]:
        """QUEUED jobs in scheduler order (priority DESC, id ASC = FIFO)."""
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM jobs
                 WHERE status = 'QUEUED'
                 ORDER BY priority DESC, id ASC
                """
            ).fetchall()
        return self._rows_to_models(rows, Job)

    def list_interrupted_jobs(self) -> List[Job]:
        """Jobs parked by recovery/checkpoint, newest first."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE status = 'INTERRUPTED' ORDER BY id DESC"
            ).fetchall()
        return self._rows_to_models(rows, Job)

    def sync_job_units(self, job_id: int) -> int:
        """Create the missing work units of a job; never touch existing ones.

        The initial state of a NEW unit is derived from the chapter's stored
        statuses, so a job created for already-summarized chapters starts
        with those units ``done`` instead of re-processing them. Returns the
        number of rows inserted (0 when the job already owned its units,
        which makes the call idempotent across resume/retry/restart).
        """
        job = self.get_job(job_id)
        if job is None:
            return 0
        chapters = self.get_chapters(
            job.novel_id, job.start_chapter_index, job.end_chapter_index
        )
        target_indices = (
            set(job.config_snapshot.chapter_indices)
            if job.config_snapshot and job.config_snapshot.chapter_indices
            else None
        )
        if target_indices is not None:
            chapters = [c for c in chapters if c.chapter_index in target_indices]
        inserted = 0
        with self._conn() as conn:
            for chapter in chapters:
                state = _initial_unit_state(chapter, job.output_mode)
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO job_chapters
                        (job_id, novel_id, chapter_index, state)
                    VALUES (?, ?, ?, ?)
                    """,
                    (job_id, job.novel_id, chapter.chapter_index, state.value),
                )
                inserted += max(0, cur.rowcount)
        return inserted

    def list_job_units(self, job_id: int) -> List[JobWorkUnit]:
        """All work units of a job, ascending by chapter index."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM job_chapters WHERE job_id = ? ORDER BY chapter_index",
                (job_id,),
            ).fetchall()
        return self._rows_to_models(rows, JobWorkUnit)

    def get_job_unit(self, job_id: int, chapter_index: int) -> Optional[JobWorkUnit]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM job_chapters WHERE job_id = ? AND chapter_index = ?",
                (job_id, chapter_index),
            ).fetchone()
        return self._row_to_model(row, JobWorkUnit)

    def set_job_unit_state(
        self,
        job_id: int,
        chapter_index: int,
        state: JobWorkUnitState,
        *,
        error_code: Optional[str] = None,
        error_message: Optional[str] = None,
        increment_attempts: bool = False,
    ) -> bool:
        """Move one work unit forward. Idempotent and forward-only.

        * an illegal transition (e.g. leaving ``done``) is REFUSED and
          returns False — a resumed/duplicated step can never undo a
          completed chapter;
        * re-sending the current state is a no-op (no timestamp churn);
        * entering a working state stamps ``started_at``; entering a
          terminal state stamps ``finished_at``.
        """
        wanted = JobWorkUnitState(state)
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM job_chapters WHERE job_id = ? AND chapter_index = ?",
                (job_id, chapter_index),
            ).fetchone()
            if row is None:
                return False
            current = JobWorkUnitState(row["state"])
            if wanted == current:
                if increment_attempts:
                    conn.execute(
                        """
                        UPDATE job_chapters
                           SET attempts = attempts + 1, updated_at = datetime('now')
                         WHERE id = ?
                        """,
                        (row["id"],),
                    )
                return False
            if wanted not in WORK_UNIT_TRANSITIONS.get(current, frozenset()):
                return False
            assignments = ["state = ?", "updated_at = datetime('now')"]
            values: List[object] = [wanted.value]
            if error_code is not None or wanted == JobWorkUnitState.FAILED:
                assignments.extend(["error_code = ?", "error_message = ?"])
                values.extend([error_code, error_message])
            if wanted in WORK_UNIT_WORKING:
                assignments.append("started_at = datetime('now')")
            if wanted in WORK_UNIT_TERMINAL:
                assignments.append("finished_at = datetime('now')")
            if increment_attempts:
                assignments.append("attempts = attempts + 1")
            values.append(row["id"])
            conn.execute(
                f"UPDATE job_chapters SET {', '.join(assignments)} WHERE id = ?",  # noqa: S608
                tuple(values),
            )
        return True

    def reset_inflight_job_units(self, job_id: int) -> List[int]:
        """Recovery: return in-flight units to ``pending``.

        A unit stuck in ``scraping``/``summarizing`` was interrupted before
        its result was persisted, so that ONE chapter must be retried. Units
        already ``scraped``/``done``/``skipped`` are untouched, which is what
        guarantees zero duplicate summaries and zero lost chapters.
        """
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT chapter_index FROM job_chapters
                 WHERE job_id = ? AND state IN ('scraping', 'summarizing')
                """,
                (job_id,),
            ).fetchall()
            conn.execute(
                """
                UPDATE job_chapters
                   SET state = 'pending', updated_at = datetime('now')
                 WHERE job_id = ? AND state IN ('scraping', 'summarizing')
                """,
                (job_id,),
            )
        return [int(row["chapter_index"]) for row in rows]

    def job_unit_counts(self, job_id: int) -> dict[str, int]:
        """Per-state unit counts for one job (progress/ETA calculations)."""
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT state, COUNT(*) AS n
                  FROM job_chapters
                 WHERE job_id = ?
                 GROUP BY state
                """,
                (job_id,),
            ).fetchall()
        return {str(row["state"]): int(row["n"]) for row in rows}

    # ------------------------------------------------------------------
    # Job logs
    # ------------------------------------------------------------------

    def append_job_log(
        self,
        job_id: int,
        level: JobLogLevel,
        message: str,
        chapter_index: Optional[int] = None,
    ) -> JobLog:
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO job_logs (job_id, level, message, chapter_index)
                VALUES (?, ?, ?, ?)
                """,
                (job_id, level.value, message, chapter_index),
            )
            row = self._fetch_by_id(conn, "job_logs", int(cur.lastrowid))
        log = self._row_to_model(row, JobLog)
        assert log is not None  # just inserted
        return log

    def list_job_logs(self, job_id: int, limit: int = 100) -> List[JobLog]:
        """Newest log lines first (``id DESC`` is monotonic even when two
        lines share the same ``created_at`` second)."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM job_logs WHERE job_id = ? ORDER BY id DESC LIMIT ?",
                (job_id, limit),
            ).fetchall()
        return self._rows_to_models(rows, JobLog)

    def list_job_logs_since(self, after_id: int, limit: int = 200) -> List[JobLog]:
        """Log lines with ``id > after_id``, oldest first (the SSE cursor).

        ``id`` is monotonic, so a single integer cursor never misses a line
        even when many share the same ``created_at`` second.
        """
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM job_logs WHERE id > ? ORDER BY id LIMIT ?",
                (int(after_id), int(limit)),
            ).fetchall()
        return self._rows_to_models(rows, JobLog)

    def max_job_log_id(self) -> int:
        """Newest log id (0 when the table is empty) — the stream's cursor."""
        with self._conn() as conn:
            row = conn.execute("SELECT COALESCE(MAX(id), 0) AS max_id FROM job_logs").fetchone()
        return int(row["max_id"]) if row is not None else 0

    def list_active_job_units(self) -> List[JobWorkUnit]:
        """Units of every non-terminal job (what the event stream polls)."""
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT u.* FROM job_chapters u
                  JOIN jobs j ON j.id = u.job_id
                 WHERE j.status IN ('QUEUED', 'SCRAPING', 'SUMMARIZING',
                                    'EXPORTING', 'PAUSED', 'INTERRUPTED')
                 ORDER BY u.job_id, u.chapter_index
                """
            ).fetchall()
        return self._rows_to_models(rows, JobWorkUnit)

    # ------------------------------------------------------------------
    # Exports
    # ------------------------------------------------------------------

    def create_export(
        self,
        job_id: int,
        format: ExportFormat,
        content_mode: ContentMode,
        file_path: str,
    ) -> Export:
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO exports (job_id, format, content_mode, file_path)
                VALUES (?, ?, ?, ?)
                """,
                (job_id, format.value, content_mode.value, file_path),
            )
            row = self._fetch_by_id(conn, "exports", int(cur.lastrowid))
        export = self._row_to_model(row, Export)
        assert export is not None  # just inserted
        return export

    def get_export(self, export_id: int) -> Optional[Export]:
        """One export row, or None when the id is unknown (Phase 2-B,
        file-serving endpoint)."""
        with self._conn() as conn:
            row = self._fetch_by_id(conn, "exports", export_id)
        return self._row_to_model(row, Export)

    def list_exports(self, job_id: Optional[int] = None) -> List[Export]:
        """Export rows newest first (``id DESC``), optionally filtered to
        one job's history (Phase 2-B, GET /api/exports).

        The existence of the referenced files is NOT checked here — the
        file-serving layer owns on-disk resolution (see
        ``exporter.file_server``).
        """
        sql = "SELECT * FROM exports"
        params: List[object] = []
        if job_id is not None:
            sql += " WHERE job_id = ?"
            params.append(job_id)
        sql += " ORDER BY id DESC"
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return self._rows_to_models(rows, Export)

    # ------------------------------------------------------------------
    # Glossary
    # ------------------------------------------------------------------

    def get_glossary(self, novel_id: int) -> List[GlossaryTerm]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM glossary WHERE novel_id = ? ORDER BY term",
                (novel_id,),
            ).fetchall()
        return self._rows_to_models(rows, GlossaryTerm)

    def upsert_glossary_term(
        self,
        novel_id: int,
        term: str,
        definition: Optional[str] = None,
        term_type: Optional[str] = None,
        first_seen_chapter: Optional[int] = None,
    ) -> GlossaryTerm:
        """Insert or merge a glossary term.

        ``definition``/``term_type`` use ``COALESCE(excluded.x, existing)``;
        ``first_seen_chapter`` keeps the EARLIEST stored value — once set it
        is never overwritten (``COALESCE(existing, excluded)``).
        """
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO glossary (novel_id, term, definition, term_type, first_seen_chapter)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(novel_id, term) DO UPDATE SET
                    definition         = COALESCE(excluded.definition, glossary.definition),
                    term_type          = COALESCE(excluded.term_type, glossary.term_type),
                    first_seen_chapter = COALESCE(glossary.first_seen_chapter, excluded.first_seen_chapter),
                    updated_at         = datetime('now')
                """,
                (novel_id, term, definition, term_type, first_seen_chapter),
            )
            row = conn.execute(
                "SELECT * FROM glossary WHERE novel_id = ? AND term = ?",
                (novel_id, term),
            ).fetchone()
        gloss = self._row_to_model(row, GlossaryTerm)
        assert gloss is not None  # just upserted
        return gloss

    # ------------------------------------------------------------------
    # Summary quality (Phase 4)
    # ------------------------------------------------------------------

    _QUALITY_COLUMNS = (
        "prompt_preset",
        "output_language",
        "summary_length",
        "glossary_enabled",
        "batching_enabled",
        "split_long_chapters",
    )

    def get_chapter_by_id(self, chapter_id: int) -> Optional[Chapter]:
        """One chapter by its primary key (quality tools address chapters by id)."""
        with self._conn() as conn:
            row = self._fetch_by_id(conn, "chapters", chapter_id)
        return self._row_to_model(row, Chapter)

    def get_novel_quality(self, novel_id: int) -> Optional[dict]:
        """Raw per-novel quality columns, or None when the novel is gone."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT prompt_preset, output_language, summary_length, "
                "glossary_enabled, batching_enabled, split_long_chapters "
                "FROM novels WHERE id = ?",
                (novel_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def update_novel_quality(self, novel_id: int, **fields: object) -> Optional[dict]:
        """Patch the quality columns; unknown keys are rejected by the caller."""
        updates = {k: v for k, v in fields.items() if k in self._QUALITY_COLUMNS}
        if not updates:
            return self.get_novel_quality(novel_id)
        assignments = ", ".join(f"{name} = ?" for name in updates)
        values = list(updates.values()) + [novel_id]
        with self._conn() as conn:
            conn.execute(f"UPDATE novels SET {assignments} WHERE id = ?", values)
        return self.get_novel_quality(novel_id)

    @staticmethod
    def _row_to_summary_version(row: sqlite3.Row) -> SummaryVersion:
        data = dict(row)
        raw_sections = data.pop("sections_json", None)
        sections = SummarySections()
        if raw_sections:
            try:
                sections = SummarySections.model_validate(json.loads(raw_sections))
            except (ValueError, TypeError):
                sections = SummarySections()
        return SummaryVersion(**data, sections=sections)

    def add_summary_version(
        self,
        chapter_id: int,
        novel_id: int,
        chapter_index: int,
        preset: str,
        summary_text: str,
        summary_html: Optional[str] = None,
        sections: Optional[SummarySections] = None,
        source: str = "job",
        rating: Optional[int] = None,
    ) -> SummaryVersion:
        """Append one version; ``version`` is the next number for the chapter.

        Append-only: the previous versions are never rewritten. The caller
        also updates the chapter row when the new version becomes active.
        """
        sections_json = (sections or SummarySections()).model_dump_json()
        with self._conn() as conn:
            next_version = int(
                conn.execute(
                    "SELECT COALESCE(MAX(version), 0) + 1 FROM summary_versions "
                    "WHERE chapter_id = ?",
                    (chapter_id,),
                ).fetchone()[0]
            )
            cur = conn.execute(
                """
                INSERT INTO summary_versions
                    (chapter_id, novel_id, chapter_index, preset, version,
                     summary_text, summary_html, sections_json, source, rating)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chapter_id,
                    novel_id,
                    chapter_index,
                    preset,
                    next_version,
                    summary_text,
                    summary_html,
                    sections_json,
                    source,
                    rating,
                ),
            )
            row = self._fetch_by_id(conn, "summary_versions", int(cur.lastrowid))
        assert row is not None
        return self._row_to_summary_version(row)

    def list_summary_versions(self, chapter_id: int, limit: int = 100) -> List[SummaryVersion]:
        """Version history, newest first."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM summary_versions WHERE chapter_id = ? "
                "ORDER BY version DESC LIMIT ?",
                (chapter_id, limit),
            ).fetchall()
        return [self._row_to_summary_version(row) for row in rows]

    def get_summary_version(self, chapter_id: int, version: int) -> Optional[SummaryVersion]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM summary_versions WHERE chapter_id = ? AND version = ?",
                (chapter_id, version),
            ).fetchone()
        return self._row_to_summary_version(row) if row is not None else None

    def activate_summary_version(
        self, chapter_id: int, version: int
    ) -> Optional[Tuple[SummaryVersion, Chapter]]:
        """Restore a stored version as the chapter's active summary.

        Appends a new ``restore`` version (so history stays linear) and copies
        its text/HTML into the chapter row. Returns None for an unknown pair.
        """
        stored = self.get_summary_version(chapter_id, version)
        if stored is None:
            return None
        restored = self.add_summary_version(
            chapter_id,
            stored.novel_id,
            stored.chapter_index,
            stored.preset,
            stored.summary_text,
            summary_html=stored.summary_html,
            sections=stored.sections,
            source="restore",
        )
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE chapters
                   SET summary_text = ?, summary_html = ?, summary_status = 'SUMMARIZED',
                       error_code = NULL, error_message = NULL, summarized_at = datetime('now')
                 WHERE id = ?
                """,
                (restored.summary_text, restored.summary_html, chapter_id),
            )
            row = self._fetch_by_id(conn, "chapters", chapter_id)
        chapter = self._row_to_model(row, Chapter)
        return (restored, chapter) if chapter is not None else None

    def set_version_rating(self, chapter_id: int, rating: int) -> Optional[SummaryVersion]:
        """Rate the ACTIVE (newest) version; 0 clears the rating."""
        value: Optional[int] = rating if rating in (1, -1) else None
        with self._conn() as conn:
            row = conn.execute(
                "SELECT id FROM summary_versions WHERE chapter_id = ? "
                "ORDER BY version DESC LIMIT 1",
                (chapter_id,),
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE summary_versions SET rating = ? WHERE id = ?", (value, row["id"])
            )
            updated = self._fetch_by_id(conn, "summary_versions", int(row["id"]))
        return self._row_to_summary_version(updated) if updated is not None else None

    def preset_stats(self) -> List[dict]:
        """Local thumbs aggregate per preset (Laplace-smoothed score)."""
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT preset,
                       COUNT(DISTINCT chapter_id) AS chapters,
                       COALESCE(SUM(CASE WHEN rating = 1 THEN 1 ELSE 0 END), 0) AS up,
                       COALESCE(SUM(CASE WHEN rating = -1 THEN 1 ELSE 0 END), 0) AS down,
                       COALESCE(AVG(LENGTH(summary_text)), 0) AS avg_chars
                  FROM summary_versions
                 GROUP BY preset
                 ORDER BY (up + 1.0) / (up + down + 2.0) DESC, preset
                """
            ).fetchall()
        stats: List[dict] = []
        for row in rows:
            up = int(row["up"])
            down = int(row["down"])
            stats.append(
                {
                    "preset_id": row["preset"],
                    "chapters": int(row["chapters"]),
                    "up": up,
                    "down": down,
                    "avg_chars": round(float(row["avg_chars"]), 1),
                    "score": round((up + 1.0) / (up + down + 2.0), 3),
                }
            )
        return stats

    def set_user_glossary_term(
        self,
        novel_id: int,
        term: str,
        definition: Optional[str] = None,
        term_type: Optional[str] = None,
    ) -> GlossaryTerm:
        """Insert/update a USER-WRITTEN glossary term (never auto-extracted)."""
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO glossary (novel_id, term, definition, term_type, user_defined)
                VALUES (?, ?, ?, ?, 1)
                ON CONFLICT(novel_id, term) DO UPDATE SET
                    definition = COALESCE(excluded.definition, glossary.definition),
                    term_type  = COALESCE(excluded.term_type, glossary.term_type),
                    user_defined = 1,
                    updated_at = datetime('now')
                """,
                (novel_id, term, definition, term_type),
            )
            row = conn.execute(
                "SELECT * FROM glossary WHERE novel_id = ? AND term = ?",
                (novel_id, term),
            ).fetchone()
        gloss = self._row_to_model(row, GlossaryTerm)
        assert gloss is not None
        return gloss

    def delete_glossary_term(self, novel_id: int, term: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM glossary WHERE novel_id = ? AND term = ?", (novel_id, term)
            )
        return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Full-text search
    # ------------------------------------------------------------------

    def search_chapters(
        self,
        query: str,
        novel_id: Optional[int] = None,
        limit: int = 50,
        start_chapter: Optional[int] = None,
        end_chapter: Optional[int] = None,
        summary_only: bool = False,
        include_annotations: bool = True,
    ) -> List[SearchResult]:
        """FTS5 search over chapter title, summary text, cleaned text, and annotations.

        Supports global search (Ctrl+K) with filters (novel_id, chapter range,
        summary_only). Hits carry neg-bm25 ranking and <mark> snippets.
        """
        if not query or not query.strip():
            return []

        q = query.strip()
        if summary_only:
            chap_query = f"summary_text: ({q})"
        else:
            chap_query = q

        with self._conn() as conn:
            has_annotations = (
                _table_exists(conn, "annotations_fts")
                and include_annotations
                and not summary_only
            )
            sql = _SEARCH_UNION_SQL if has_annotations else _SEARCH_SQL
            params = {
                "query": chap_query,
                "novel_id": novel_id,
                "start_chapter": start_chapter,
                "end_chapter": end_chapter,
                "limit": limit,
            }
            try:
                rows = conn.execute(sql, params).fetchall()
            except sqlite3.OperationalError:
                return []
        return self._rows_to_models(rows, SearchResult)

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------

    def get_setting(self, key: str) -> Optional[Setting]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM settings WHERE key = ?", (key,)).fetchone()
        return self._row_to_model(row, Setting)

    def set_setting(self, key: str, value: str) -> Setting:
        """UPSERT one setting; ``value`` is the JSON-encoded string as given."""
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
            row = conn.execute("SELECT * FROM settings WHERE key = ?", (key,)).fetchone()
        setting = self._row_to_model(row, Setting)
        assert setting is not None  # just upserted
        return setting

    # ------------------------------------------------------------------
    # Provider prompt-preset mappings (additive; table from migration 0061)
    # ------------------------------------------------------------------

    def get_provider_preset_mapping(self, provider_id: str) -> Optional[dict]:
        """Raw ``provider_preset_mappings`` row as a dict, or None."""
        try:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT provider_id, preset_id, response_parser_json "
                    "FROM provider_preset_mappings WHERE provider_id = ?",
                    (provider_id,),
                ).fetchone()
        except sqlite3.OperationalError:
            return None  # pre-0061 partial fixtures
        return dict(row) if row is not None else None

    def set_provider_preset_mapping(
        self, provider_id: str, preset_id: Optional[str], response_parser_json: str = "{}"
    ) -> None:
        """UPSERT one provider → prompt-preset mapping."""
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO provider_preset_mappings
                    (provider_id, preset_id, response_parser_json, updated_at)
                VALUES (?, ?, ?, datetime('now'))
                ON CONFLICT(provider_id) DO UPDATE SET
                    preset_id = excluded.preset_id,
                    response_parser_json = excluded.response_parser_json,
                    updated_at = datetime('now')
                """,
                (provider_id, preset_id, response_parser_json),
            )

    def delete_provider_preset_mapping(self, provider_id: str) -> None:
        """Remove a provider's prompt-preset mapping (orphan cleanup)."""
        try:
            with self._conn() as conn:
                conn.execute(
                    "DELETE FROM provider_preset_mappings WHERE provider_id = ?",
                    (provider_id,),
                )
        except sqlite3.OperationalError:
            pass  # pre-0061 partial fixtures

    def list_settings(self) -> List[Setting]:
        """All settings ordered by key.

        Additive helper beyond the frozen Phase 0 method list — required by
        ``GET /api/settings`` whose ``SettingsResponse`` carries every row.
        """
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM settings ORDER BY key").fetchall()
        return self._rows_to_models(rows, Setting)

    # ------------------------------------------------------------------
    # Reader (v3, additive) — reading progress + bookmarks/highlights/notes
    # ------------------------------------------------------------------

    def get_chapter(self, novel_id: int, chapter_index: int) -> Optional[Chapter]:
        """One chapter row (any status) — the reader's refresh/preflight lookup."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM chapters WHERE novel_id = ? AND chapter_index = ?",
                (novel_id, chapter_index),
            ).fetchone()
        return self._row_to_model(row, Chapter)

    def get_last_session(self) -> Optional[dict]:
        """Most recently updated reading position across ALL novels.

        Returns a plain dict (novel title + reading position) for the
        reader-v4 launch flow; None when no position has ever been stored.
        """
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT rp.novel_id            AS novel_id,
                       n.title                AS novel_title,
                       rp.chapter_index       AS chapter_index,
                       rp.reading_mode        AS reading_mode,
                       rp.updated_at          AS updated_at
                  FROM reading_progress rp
                  JOIN novels n ON n.id = rp.novel_id
                 ORDER BY rp.updated_at DESC, rp.id DESC
                 LIMIT 1
                """
            ).fetchone()
        return dict(row) if row is not None else None

    def find_active_job_for_chapter(
        self, novel_id: int, chapter_index: int
    ) -> Optional[Job]:
        """A non-terminal job whose range covers one chapter (or None).

        Used by the reader's re-summarize endpoint to hand back the existing
        job instead of queueing a duplicate for the same chapter.
        """
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT * FROM jobs
                 WHERE novel_id = ?
                   AND start_chapter_index <= ?
                   AND end_chapter_index >= ?
                   AND status IN ('QUEUED', 'SCRAPING', 'SUMMARIZING',
                                  'EXPORTING', 'PAUSED', 'INTERRUPTED')
                 ORDER BY id DESC
                 LIMIT 1
                """,
                (novel_id, chapter_index, chapter_index),
            ).fetchone()
        return self._row_to_model(row, Job)

    def get_chapter_content(self, novel_id: int, chapter_index: int) -> Optional[Chapter]:
        """One chapter row (original pane); None when the row is missing."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM chapters WHERE novel_id = ? AND chapter_index = ?",
                (novel_id, chapter_index),
            ).fetchone()
        return self._row_to_model(row, Chapter)

    def list_reading_progress(self, novel_id: int) -> List[ReadingProgress]:
        """All stored reading positions of a novel, most recent first."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM reading_progress WHERE novel_id = ? "
                "ORDER BY updated_at DESC, id DESC",
                (novel_id,),
            ).fetchall()
        return self._rows_to_models(rows, ReadingProgress)

    def upsert_reading_progress(
        self,
        novel_id: int,
        chapter_index: int,
        position: float,
        reading_mode: str = "summary",
    ) -> ReadingProgress:
        """Store/refresh one pane's reading position for a chapter.

        ``position`` is the scroll/page fraction in [0, 1]. The upsert keeps
        one row per (novel, chapter, mode) and stamps ``updated_at`` so the
        "most recent position" query stays trivial.
        """
        clamped = max(0.0, min(1.0, float(position)))
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO reading_progress
                    (novel_id, chapter_index, position, reading_mode, updated_at)
                VALUES (?, ?, ?, ?, datetime('now'))
                ON CONFLICT(novel_id, chapter_index, reading_mode) DO UPDATE SET
                    position = excluded.position,
                    updated_at = datetime('now')
                """,
                (novel_id, chapter_index, clamped, reading_mode),
            )
            row = conn.execute(
                "SELECT * FROM reading_progress WHERE novel_id = ? "
                "AND chapter_index = ? AND reading_mode = ?",
                (novel_id, chapter_index, reading_mode),
            ).fetchone()
        progress = self._row_to_model(row, ReadingProgress)
        assert progress is not None  # just upserted
        return progress

    def list_reader_annotations(
        self,
        novel_id: int,
        chapter_index: Optional[int] = None,
    ) -> List[ReaderAnnotation]:
        """Saved bookmarks/highlights/notes of a novel, optionally scoped to
        one chapter; newest first within the scope."""
        sql = "SELECT * FROM reader_annotations WHERE novel_id = ?"
        params: List[object] = [novel_id]
        if chapter_index is not None:
            sql += " AND chapter_index = ?"
            params.append(chapter_index)
        sql += " ORDER BY chapter_index, start_offset IS NULL, start_offset, id"
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return self._rows_to_models(rows, ReaderAnnotation)

    def create_reader_annotation(
        self,
        novel_id: int,
        chapter_index: int,
        kind: str,
        mode: str = "summary",
        color: Optional[str] = None,
        start_offset: Optional[int] = None,
        end_offset: Optional[int] = None,
        excerpt: Optional[str] = None,
        note: Optional[str] = None,
        position: float = 0.0,
    ) -> ReaderAnnotation:
        """Insert one bookmark/highlight/note row and return it."""
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO reader_annotations
                    (novel_id, chapter_index, kind, mode, color, start_offset,
                     end_offset, excerpt, note, position)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    novel_id,
                    chapter_index,
                    kind,
                    mode,
                    color,
                    start_offset,
                    end_offset,
                    excerpt,
                    note,
                    max(0.0, min(1.0, float(position))),
                ),
            )
            row = conn.execute(
                "SELECT * FROM reader_annotations WHERE id = last_insert_rowid()"
            ).fetchone()
        annotation = self._row_to_model(row, ReaderAnnotation)
        assert annotation is not None  # just inserted
        return annotation

    def update_reader_annotation(
        self,
        annotation_id: int,
        color: Optional[str] = None,
        note: Optional[str] = None,
    ) -> Optional[ReaderAnnotation]:
        """Partial update of one annotation; None when the id is unknown."""
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE reader_annotations
                   SET color = COALESCE(?, color),
                       note = COALESCE(?, note),
                       updated_at = datetime('now')
                 WHERE id = ?
                """,
                (color, note, annotation_id),
            )
            row = conn.execute(
                "SELECT * FROM reader_annotations WHERE id = ?", (annotation_id,)
            ).fetchone()
        return self._row_to_model(row, ReaderAnnotation)

    def delete_reader_annotation(self, annotation_id: int) -> bool:
        """Remove one annotation; True when a row was deleted."""
        with self._conn() as conn:
            return conn.execute(
                "DELETE FROM reader_annotations WHERE id = ?", (annotation_id,)
            ).rowcount > 0

    # ------------------------------------------------------------------
    # Phase 2: Automation v2 steps & provider health (additive)
    # ------------------------------------------------------------------

    def append_automation_step(
        self,
        job_id: int,
        step: str,
        *,
        status: str = "info",
        detail: str = "",
        chapter_index: Optional[int] = None,
        provider_id: Optional[str] = None,
        duration_ms: Optional[int] = None,
        screenshot_path: Optional[str] = None,
        keep_last: int = 50,
    ) -> Optional[AutomationStep]:
        """Record an automation step and keep only the newest ``keep_last`` per job."""
        with self._conn() as conn:
            has_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'automation_steps'"
            ).fetchone()
            if not has_table:
                return None
            cur = conn.execute(
                """
                INSERT INTO automation_steps
                    (job_id, chapter_index, provider_id, step, status, detail,
                     duration_ms, screenshot_path)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    chapter_index,
                    provider_id,
                    step,
                    status,
                    detail[:1000],
                    duration_ms,
                    screenshot_path,
                ),
            )
            if keep_last > 0:
                conn.execute(
                    """
                    DELETE FROM automation_steps
                     WHERE job_id = ?
                       AND id NOT IN (
                           SELECT id FROM automation_steps
                            WHERE job_id = ?
                            ORDER BY id DESC
                            LIMIT ?
                       )
                    """,
                    (job_id, job_id, int(keep_last)),
                )
            row = self._fetch_by_id(conn, "automation_steps", int(cur.lastrowid))
        return self._row_to_model(row, AutomationStep)

    def list_automation_steps(self, job_id: int, limit: int = 20) -> List[AutomationStep]:
        """Return the newest ``limit`` automation steps for a job (newest first)."""
        with self._conn() as conn:
            has_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'automation_steps'"
            ).fetchone()
            if not has_table:
                return []
            rows = conn.execute(
                "SELECT * FROM automation_steps WHERE job_id = ? ORDER BY id DESC LIMIT ?",
                (job_id, int(limit)),
            ).fetchall()
        return self._rows_to_models(rows, AutomationStep)

    def record_provider_doctor(
        self,
        provider_id: str,
        provider_name: str,
        url: str,
        *,
        status: str,
        message: str = "",
    ) -> Optional[ProviderHealthRecord]:
        """Persist the latest Doctor v2 outcome for a provider."""
        with self._conn() as conn:
            has_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'provider_health'"
            ).fetchone()
            if not has_table:
                return None
            conn.execute(
                """
                INSERT INTO provider_health
                    (provider_id, provider_name, url, last_doctor_status,
                     last_doctor_at, last_doctor_message, updated_at)
                VALUES (?, ?, ?, ?, datetime('now'), ?, datetime('now'))
                ON CONFLICT(provider_id) DO UPDATE SET
                    provider_name       = excluded.provider_name,
                    url                 = excluded.url,
                    last_doctor_status  = excluded.last_doctor_status,
                    last_doctor_at      = datetime('now'),
                    last_doctor_message = excluded.last_doctor_message,
                    updated_at          = datetime('now')
                """,
                (provider_id, provider_name, url, status, message[:1000]),
            )
            row = conn.execute(
                "SELECT * FROM provider_health WHERE provider_id = ?",
                (provider_id,),
            ).fetchone()
        return self._row_to_health_model(row)

    def record_provider_attempt(
        self,
        provider_id: str,
        provider_name: str,
        url: str,
        *,
        ok: bool,
        response_ms: Optional[int] = None,
        error: Optional[str] = None,
    ) -> Optional[ProviderHealthRecord]:
        """Increment attempt counters and response-time totals for a provider."""
        with self._conn() as conn:
            has_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'provider_health'"
            ).fetchone()
            if not has_table:
                return None
            succ = 1 if ok else 0
            fail = 0 if ok else 1
            ms = max(0, int(response_ms)) if (ok and response_ms is not None) else 0
            err_val = None if ok else ((error or "")[:500] or None)
            conn.execute(
                """
                INSERT INTO provider_health
                    (provider_id, provider_name, url, total_attempts,
                     success_count, failure_count, total_response_ms,
                     last_error, updated_at)
                VALUES (?, ?, ?, 1, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(provider_id) DO UPDATE SET
                    provider_name     = excluded.provider_name,
                    url               = excluded.url,
                    total_attempts    = provider_health.total_attempts + 1,
                    success_count     = provider_health.success_count + excluded.success_count,
                    failure_count     = provider_health.failure_count + excluded.failure_count,
                    total_response_ms = provider_health.total_response_ms + excluded.total_response_ms,
                    last_error        = COALESCE(excluded.last_error, provider_health.last_error),
                    updated_at        = datetime('now')
                """,
                (provider_id, provider_name, url, succ, fail, ms, err_val),
            )
            row = conn.execute(
                "SELECT * FROM provider_health WHERE provider_id = ?",
                (provider_id,),
            ).fetchone()
        return self._row_to_health_model(row)

    def get_provider_health(self, provider_id: str) -> Optional[ProviderHealthRecord]:
        with self._conn() as conn:
            has_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'provider_health'"
            ).fetchone()
            if not has_table:
                return None
            row = conn.execute(
                "SELECT * FROM provider_health WHERE provider_id = ?",
                (provider_id,),
            ).fetchone()
        return self._row_to_health_model(row)

    def list_provider_health(self) -> List[ProviderHealthRecord]:
        with self._conn() as conn:
            has_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'provider_health'"
            ).fetchone()
            if not has_table:
                return []
            rows = conn.execute(
                "SELECT * FROM provider_health ORDER BY updated_at DESC, provider_id ASC"
            ).fetchall()
        return [m for m in (self._row_to_health_model(r) for r in rows) if m is not None]

    @staticmethod
    def _row_to_health_model(row: Optional[sqlite3.Row]) -> Optional[ProviderHealthRecord]:
        if row is None:
            return None
        data = dict(row)
        total = int(data.get("total_attempts") or 0)
        succ = int(data.get("success_count") or 0)
        total_ms = int(data.get("total_response_ms") or 0)
        success_rate = round(succ / total, 4) if total > 0 else None
        avg_ms = round(total_ms / succ) if succ > 0 and total_ms > 0 else None
        return ProviderHealthRecord(
            provider_id=data["provider_id"],
            provider_name=data["provider_name"],
            url=data["url"],
            last_doctor_status=data.get("last_doctor_status"),
            last_doctor_at=data.get("last_doctor_at"),
            last_doctor_message=data.get("last_doctor_message"),
            total_attempts=total,
            success_count=succ,
            failure_count=int(data.get("failure_count") or 0),
            success_rate=success_rate,
            avg_response_ms=avg_ms,
            last_error=data.get("last_error"),
            updated_at=data.get("updated_at"),
        )


    # ------------------------------------------------------------------
    # Phase 6: Collections & Reorder
    # ------------------------------------------------------------------

    def reorder_novels(self, novel_ids: List[int]) -> None:
        """Update sort_order for a list of novels based on array index."""
        with self._conn() as conn:
            for idx, nid in enumerate(novel_ids):
                conn.execute(
                    "UPDATE novels SET sort_order = ?, updated_at = datetime('now') WHERE id = ?",
                    (idx, int(nid)),
                )

    def list_collections(self) -> List[Collection]:
        """All collections with associated novel counts, ordered by sort_order."""
        sql = """
        SELECT c.*,
               COUNT(nc.novel_id) AS novel_count
          FROM collections c
          LEFT JOIN novel_collections nc ON nc.collection_id = c.id
         GROUP BY c.id
         ORDER BY c.sort_order ASC, c.name ASC
        """
        with self._conn() as conn:
            if not _table_exists(conn, "collections"):
                return []
            rows = conn.execute(sql).fetchall()
        return self._rows_to_models(rows, Collection)

    def create_collection(self, name: str, description: Optional[str] = None) -> Collection:
        """Create a new collection shelf."""
        with self._conn() as conn:
            # get current max sort_order
            max_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) FROM collections"
            ).fetchone()[0]
            cur = conn.execute(
                "INSERT INTO collections (name, description, sort_order) VALUES (?, ?, ?)",
                (name.strip(), description.strip() if description else None, max_order + 1),
            )
            cid = int(cur.lastrowid)
            row = conn.execute(
                "SELECT c.*, 0 AS novel_count FROM collections c WHERE c.id = ?", (cid,)
            ).fetchone()
        col = self._row_to_model(row, Collection)
        assert col is not None
        return col

    def update_collection(
        self,
        collection_id: int,
        name: Optional[str] = None,
        description: Optional[str] = None,
        sort_order: Optional[int] = None,
    ) -> Optional[Collection]:
        """Update an existing collection shelf."""
        assignments = []
        values = []
        if name is not None:
            assignments.append("name = ?")
            values.append(name.strip())
        if description is not None:
            assignments.append("description = ?")
            values.append(description.strip() if description else None)
        if sort_order is not None:
            assignments.append("sort_order = ?")
            values.append(int(sort_order))

        if not assignments:
            with self._conn() as conn:
                row = conn.execute(
                    """
                    SELECT c.*, COUNT(nc.novel_id) AS novel_count
                      FROM collections c
                      LEFT JOIN novel_collections nc ON nc.collection_id = c.id
                     WHERE c.id = ?
                     GROUP BY c.id
                    """,
                    (collection_id,),
                ).fetchone()
            return self._row_to_model(row, Collection)

        values.append(collection_id)
        with self._conn() as conn:
            cur = conn.execute(
                f"UPDATE collections SET {', '.join(assignments)} WHERE id = ?",
                tuple(values),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                """
                SELECT c.*, COUNT(nc.novel_id) AS novel_count
                  FROM collections c
                  LEFT JOIN novel_collections nc ON nc.collection_id = c.id
                 WHERE c.id = ?
                 GROUP BY c.id
                """,
                (collection_id,),
            ).fetchone()
        return self._row_to_model(row, Collection)

    def delete_collection(self, collection_id: int) -> bool:
        """Delete a collection shelf (novel_collections rows cascade)."""
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM collections WHERE id = ?", (collection_id,))
            return cur.rowcount > 0

    def set_novel_collections(self, novel_id: int, collection_ids: List[int]) -> None:
        """Assign novel to a set of collections."""
        with self._conn() as conn:
            conn.execute("DELETE FROM novel_collections WHERE novel_id = ?", (novel_id,))
            for cid in collection_ids:
                conn.execute(
                    "INSERT OR IGNORE INTO novel_collections (novel_id, collection_id) VALUES (?, ?)",
                    (novel_id, int(cid)),
                )

    def mark_chapters_read(self, novel_id: int, chapter_indices: List[int], is_read: bool = True) -> int:
        """Mark chapters as read or unread, updating chapters.is_read and read_at."""
        if not chapter_indices:
            return 0
        placeholders = ", ".join("?" for _ in chapter_indices)
        val = 1 if is_read else 0
        with self._conn() as conn:
            cur = conn.execute(
                f"UPDATE chapters SET is_read = ?, read_at = CASE WHEN ? = 1 THEN datetime('now') ELSE NULL END WHERE novel_id = ? AND chapter_index IN ({placeholders})",
                (val, val, novel_id, *chapter_indices),
            )
            count = cur.rowcount
            if is_read and count > 0:
                max_idx = max(chapter_indices)
                conn.execute(
                    """
                    INSERT INTO reading_progress (novel_id, chapter_index, position, reading_mode)
                    VALUES (?, ?, 1.0, 'summary')
                    ON CONFLICT(novel_id, chapter_index, reading_mode) DO UPDATE
                    SET position = 1.0, updated_at = datetime('now')
                    """,
                    (novel_id, max_idx),
                )
        return count

    def mark_chapters_range(
        self, novel_id: int, from_index: int, to_index: int, is_read: bool = True
    ) -> int:
        """Mark an inclusive range of chapter_index values as read/unread in one UPDATE."""
        lo, hi = (from_index, to_index) if from_index <= to_index else (to_index, from_index)
        val = 1 if is_read else 0
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE chapters SET is_read = ?, read_at = CASE WHEN ? = 1 THEN datetime('now') ELSE NULL END WHERE novel_id = ? AND chapter_index BETWEEN ? AND ?",
                (val, val, novel_id, lo, hi),
            )
            return cur.rowcount

    def mark_chapters_previous(
        self, novel_id: int, index: int, is_read: bool = True
    ) -> int:
        """Mark all chapters with chapter_index <= index as read/unread in one UPDATE."""
        val = 1 if is_read else 0
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE chapters SET is_read = ?, read_at = CASE WHEN ? = 1 THEN datetime('now') ELSE NULL END WHERE novel_id = ? AND chapter_index <= ?",
                (val, val, novel_id, index),
            )
            return cur.rowcount

    def delete_chapters_bulk(self, novel_id: int, chapter_indices: List[int]) -> int:
        """Bulk delete specific chapters by chapter index."""
        if not chapter_indices:
            return 0
        placeholders = ", ".join("?" for _ in chapter_indices)
        with self._conn() as conn:
            cur = conn.execute(
                f"DELETE FROM chapters WHERE novel_id = ? AND chapter_index IN ({placeholders})",
                (novel_id, *chapter_indices),
            )
            return cur.rowcount
