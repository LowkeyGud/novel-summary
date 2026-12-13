"""SQLite connection factory, startup backup, and schema migration runner.

Every connection gets the runtime pragmas required by the frozen contract in
``contracts/schema.sql`` (WAL journal, foreign keys, busy timeout, NORMAL
synchronous). ``init_db`` backs up existing databases (keeping the last 5),
applies ``contracts/schema.sql`` once on fresh files, and runs forward-only
numbered ``.sql`` migrations recorded in the ``schema_version`` table.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from logging_config import get_logger

logger = get_logger("sidecar.db.connection")

#: Latest schema version matching the highest numbered SQL migration file.
SCHEMA_VERSION = 66

#: Number of startup DB backups retained under ``<data_dir>/backups``.
DEFAULT_BACKUP_KEEP = 5

_MIGRATION_FILE_RE = re.compile(r"^(\d+)_([A-Za-z0-9_-]+)\.sql$")

_CREATE_SCHEMA_VERSION_SQL = """
CREATE TABLE IF NOT EXISTS schema_version (
  version INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  checksum TEXT NOT NULL,
  applied_at TEXT NOT NULL DEFAULT (datetime('now'))
)
"""


def _rebuild_reading_progress_v3(conn: sqlite3.Connection) -> None:
    """v3 step: rebuild reading_progress with reading_mode in the unique key.

    The rebuild only runs when the source table exists (partial legacy test
    fixtures may omit it). Every preserved row becomes the summary pane's
    position; fresh v3 databases get the same shape from schema.sql.
    """
    has_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'reading_progress'"
    ).fetchone()
    if not has_table:
        return
    conn.execute(
        """
        CREATE TABLE reading_progress_v3 (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          novel_id INTEGER NOT NULL REFERENCES novels(id),
          chapter_index INTEGER NOT NULL,
          position REAL DEFAULT 0,
          reading_mode TEXT NOT NULL DEFAULT 'summary',
          updated_at TEXT NOT NULL DEFAULT (datetime('now')),
          UNIQUE(novel_id, chapter_index, reading_mode)
        )
        """
    )
    conn.execute(
        """
        INSERT INTO reading_progress_v3 (id, novel_id, chapter_index, position,
                                         reading_mode, updated_at)
        SELECT id, novel_id, chapter_index, position, 'summary', updated_at
        FROM reading_progress
        """
    )
    conn.execute("DROP TABLE reading_progress")
    conn.execute("ALTER TABLE reading_progress_v3 RENAME TO reading_progress")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_reading_progress_novel ON reading_progress(novel_id)"
    )

#: In-place migrations: ``{N: steps}`` upgrades a database at
#: ``user_version == N`` to ``N + 1``. A step is either a SQL string or a
#: callable ``step(conn)`` for steps that must check the live schema first
#: (SQLite has no ADD COLUMN IF NOT EXISTS / procedural blocks). Every step
#: must be idempotent in effect, run exactly once per version step (guarded
#: by the user_version stamp below), and be only ADDITIVE (new columns/
#: tables/indexes or non-destructive rebuilds), never data-destroying.
def _add_jobs_origin(conn: sqlite3.Connection) -> None:
    """v4 step: jobs.origin ('job' | 'reader'), additive with a default.

    Skipped when the jobs table is absent (partial legacy fixtures). SQLite
    has no ADD COLUMN IF NOT EXISTS, and the version guard makes a single
    attempt safe.
    """
    has_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'jobs'"
    ).fetchone()
    if not has_table:
        return
    conn.execute("ALTER TABLE jobs ADD COLUMN origin TEXT NOT NULL DEFAULT 'job'")


MIGRATIONS: dict[int, tuple] = {
    # v3 -> v4: jobs.origin — where a job came from. Reader-initiated
    # single-chapter refreshes are recorded as 'reader' so the runner can
    # skip EXPORTING for them; every pre-existing row keeps the default.
    3: (
        _add_jobs_origin,
    ),
    # v1 -> v2: chapters.summary_html (rich HTML of the AI response).
    1: (
        "ALTER TABLE chapters ADD COLUMN summary_html TEXT;",
    ),
    # v2 -> v3: reader feature tables. reading_progress gains reading_mode in
    # its unique key — SQLite cannot alter a constraint, so the table is
    # rebuilt (rows preserved, every existing position becomes the summary
    # pane's position). reader_annotations is brand-new. The rebuild is
    # skipped when the source table is absent (partial legacy fixtures);
    # real v1/v2 databases always carry it.
    2: (
        _rebuild_reading_progress_v3,
        "CREATE TABLE IF NOT EXISTS reader_annotations ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " novel_id INTEGER NOT NULL REFERENCES novels(id),"
        " chapter_index INTEGER NOT NULL,"
        " kind TEXT NOT NULL,"
        " mode TEXT NOT NULL DEFAULT 'summary',"
        " color TEXT,"
        " start_offset INTEGER,"
        " end_offset INTEGER,"
        " excerpt TEXT,"
        " note TEXT,"
        " position REAL DEFAULT 0,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')),"
        " updated_at TEXT NOT NULL DEFAULT (datetime('now')))",
        "CREATE INDEX IF NOT EXISTS idx_reader_annotations_novel "
        "ON reader_annotations(novel_id)",
        "CREATE INDEX IF NOT EXISTS idx_reader_annotations_chapter "
        "ON reader_annotations(novel_id, chapter_index)",
    ),
}


def get_schema_path() -> Path:
    """Locate the frozen ``contracts/schema.sql`` for the current run mode.

    * Frozen (PyInstaller) mode: ``<sys._MEIPASS>/contracts/schema.sql`` —
      the build script bundles the contracts directory next to the exe.
    * Source mode: ``<repo root>/contracts/schema.sql`` — two directory
      levels above this file (``sidecar/db/connection.py``).

    Raises ``FileNotFoundError`` with an actionable message when the schema
    file is missing (broken bundle / trimmed checkout).
    """
    if getattr(sys, "frozen", False):  # PyInstaller sets sys.frozen
        base = Path(getattr(sys, "_MEIPASS", ""))
        path = base / "contracts" / "schema.sql"
    else:
        path = Path(__file__).resolve().parents[2] / "contracts" / "schema.sql"
    if not path.is_file():
        raise FileNotFoundError(
            f"contracts/schema.sql not found at {path!s}. "
            "In frozen mode ensure the PyInstaller build bundles the "
            "'contracts' directory; in source mode run from a complete repo checkout."
        )
    return path


def get_migrations_dir() -> Path:
    """Locate the ``sidecar/db/migrations`` directory for source or frozen mode."""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", ""))
        path = base / "db" / "migrations"
    else:
        path = Path(__file__).resolve().parent / "migrations"
    if not path.is_dir():
        raise FileNotFoundError(
            f"migrations directory not found at {path!s}. "
            "In frozen mode ensure build-sidecar.ps1 bundles 'sidecar\\db\\migrations'."
        )
    return path


def discover_migrations(migrations_dir: Optional[Path] = None) -> list[tuple[int, str, Path]]:
    """Return ``[(version, filename, path), ...]`` sorted ascending by version."""
    directory = Path(migrations_dir) if migrations_dir is not None else get_migrations_dir()
    found: dict[int, tuple[str, Path]] = {}
    for entry in sorted(directory.iterdir()):
        if not entry.is_file():
            continue
        match = _MIGRATION_FILE_RE.match(entry.name)
        if not match:
            continue
        version = int(match.group(1))
        if version in found:
            raise ValueError(
                f"Duplicate migration version {version}: {found[version][0]} and {entry.name}"
            )
        found[version] = (entry.name, entry)
    return [(ver, name, path) for ver, (name, path) in sorted(found.items())]


def backup_database(
    db_path: Path | str,
    *,
    backup_dir: Optional[Path | str] = None,
    keep: int = DEFAULT_BACKUP_KEEP,
) -> Optional[Path]:
    """Create a consistent SQLite backup of an existing DB and prune old copies.

    Uses ``sqlite3.Connection.backup`` so any pending WAL frames are included.
    Returns the created backup path, or ``None`` if ``db_path`` does not exist
    or is empty. Keeps at most ``keep`` newest backups.
    """
    source = Path(db_path)
    if not source.is_file() or source.stat().st_size == 0:
        return None

    target_dir = Path(backup_dir) if backup_dir is not None else source.parent / "backups"
    target_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    candidate = target_dir / f"novel-summary-{stamp}.db"
    seq = 1
    while candidate.exists():
        candidate = target_dir / f"novel-summary-{stamp}-{seq}.db"
        seq += 1

    src_conn = sqlite3.connect(str(source))
    dst_conn = sqlite3.connect(str(candidate))
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    if keep >= 0:
        backups = sorted(
            (p for p in target_dir.glob("novel-summary-*.db") if p.is_file()),
            key=lambda p: p.name,
            reverse=True,
        )
        for stale in backups[keep:]:
            try:
                stale.unlink()
            except OSError as exc:
                logger.warning("failed to prune old DB backup %s: %s", stale, exc)

    logger.info("database backup created: %s", candidate.name)
    return candidate


def connect(db_path: Path | str) -> sqlite3.Connection:
    """Open a new SQLite connection with the frozen runtime pragmas applied.

    The caller owns the connection (and must close it). ``Repository``
    wraps this so each operation uses one short-lived connection, which is
    safe under FastAPI's threadpool and lets SQLite's WAL mode multiplex
    readers with the single writer.
    """
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    # journal_mode is persistent but idempotent; the rest are per-connection.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.commit()
    return conn


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _execute_sql_atomic(conn: sqlite3.Connection, sql: str) -> None:
    """Execute a multi-statement SQL migration inside a single transaction."""
    stripped = sql.strip()
    if not stripped:
        return
    try:
        conn.executescript(f"BEGIN;\n{stripped}\nCOMMIT;")
    except sqlite3.Error:
        if conn.in_transaction:
            conn.rollback()
        raise


def _backfill_schema_version(
    conn: sqlite3.Connection,
    up_to_version: int,
    migrations: list[tuple[int, str, Path]],
) -> None:
    """Ensure ``schema_version`` records all versions <= ``up_to_version``."""
    conn.execute(_CREATE_SCHEMA_VERSION_SQL)
    by_version = {ver: (name, path) for ver, name, path in migrations}
    existing = {
        int(row[0]) for row in conn.execute("SELECT version FROM schema_version").fetchall()
    }
    for ver in range(1, up_to_version + 1):
        if ver in existing:
            continue
        if ver == 1:
            name = "0001_contracts_schema.sql"
            checksum = hashlib.sha256(b"contracts/schema.sql").hexdigest()
        elif ver in by_version:
            name, path = by_version[ver]
            checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            name = f"{ver:04d}_legacy.sql"
            checksum = hashlib.sha256(name.encode("utf-8")).hexdigest()
        conn.execute(
            "INSERT INTO schema_version (version, name, checksum) VALUES (?, ?, ?)",
            (ver, name, checksum),
        )
    conn.commit()


def _apply_scraper_v2_guarded(conn: sqlite3.Connection) -> None:
    """v6 step: Scraper v2 additive columns, guarded for partial test fixtures."""
    if _table_exists(conn, "novels"):
        cols = {row[1] for row in conn.execute("PRAGMA table_info(novels)").fetchall()}
        if "new_chapters_count" not in cols:
            conn.execute("ALTER TABLE novels ADD COLUMN new_chapters_count INTEGER NOT NULL DEFAULT 0")
        if "last_checked_at" not in cols:
            conn.execute("ALTER TABLE novels ADD COLUMN last_checked_at TEXT")
    if _table_exists(conn, "chapters"):
        cols = {row[1] for row in conn.execute("PRAGMA table_info(chapters)").fetchall()}
        if "volume" not in cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN volume TEXT")
        if "toc_changed" not in cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN toc_changed INTEGER NOT NULL DEFAULT 0")
        if "quality_flag" not in cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN quality_flag TEXT")
    conn.commit()


def _apply_durable_jobs_guarded(conn: sqlite3.Connection) -> None:
    """v8 step: durable job engine, guarded for partial test fixtures.

    Real databases always carry ``jobs``; a trimmed fixture without it gets
    the new work-unit table only when the parent table exists (its foreign
    key would otherwise dangle).
    """
    if not _table_exists(conn, "jobs"):
        return
    cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    if "priority" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN priority INTEGER NOT NULL DEFAULT 0")
    if "run_when_away" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN run_when_away INTEGER NOT NULL DEFAULT 0")
    if "resume_after" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN resume_after TEXT")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS job_chapters (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          job_id INTEGER NOT NULL REFERENCES jobs(id),
          novel_id INTEGER NOT NULL,
          chapter_index INTEGER NOT NULL,
          state TEXT NOT NULL DEFAULT 'pending',
          attempts INTEGER NOT NULL DEFAULT 0,
          error_code TEXT,
          error_message TEXT,
          started_at TEXT,
          finished_at TEXT,
          updated_at TEXT NOT NULL DEFAULT (datetime('now')),
          UNIQUE(job_id, chapter_index)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_job_chapters_state "
        "ON job_chapters(job_id, state)"
    )
    conn.commit()


def _clear_novel_preset_columns_guarded(conn: sqlite3.Connection) -> None:
    """v66 step: retire per-novel preset columns (settings-only control).

    Clears ``novels.prompt_preset`` / ``novels.default_preset_id`` when those
    columns exist; partial fixtures without them keep opening.
    """
    if not _table_exists(conn, "novels"):
        return
    cols = {row[1] for row in conn.execute("PRAGMA table_info(novels)").fetchall()}
    for column in ("prompt_preset", "default_preset_id"):
        if column in cols:
            conn.execute(f"UPDATE novels SET {column} = NULL WHERE {column} IS NOT NULL")


def _apply_summary_quality_guarded(conn: sqlite3.Connection) -> None:
    """v9 step: summary quality (Phase 4), guarded for partial fixtures.

    Only touches the tables that exist, so trimmed legacy test fixtures keep
    opening while real databases get every new column and the version table.
    """
    if _table_exists(conn, "novels"):
        cols = {row[1] for row in conn.execute("PRAGMA table_info(novels)").fetchall()}
        for column, ddl in (
            ("prompt_preset", "prompt_preset TEXT"),
            ("output_language", "output_language TEXT"),
            ("summary_length", "summary_length TEXT"),
            ("glossary_enabled", "glossary_enabled INTEGER NOT NULL DEFAULT 0"),
            ("batching_enabled", "batching_enabled INTEGER NOT NULL DEFAULT 0"),
            ("split_long_chapters", "split_long_chapters INTEGER NOT NULL DEFAULT 1"),
        ):
            if column not in cols:
                conn.execute(f"ALTER TABLE novels ADD COLUMN {ddl}")
    if _table_exists(conn, "glossary"):
        cols = {row[1] for row in conn.execute("PRAGMA table_info(glossary)").fetchall()}
        if "user_defined" not in cols:
            conn.execute(
                "ALTER TABLE glossary ADD COLUMN user_defined INTEGER NOT NULL DEFAULT 0"
            )
    if _table_exists(conn, "jobs"):
        cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        if "prompt_preset" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN prompt_preset TEXT")
    if _table_exists(conn, "chapters"):
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS summary_versions (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              chapter_id INTEGER NOT NULL REFERENCES chapters(id),
              novel_id INTEGER NOT NULL,
              chapter_index INTEGER NOT NULL,
              preset TEXT NOT NULL DEFAULT 'standard',
              version INTEGER NOT NULL,
              summary_text TEXT NOT NULL,
              summary_html TEXT,
              sections_json TEXT,
              source TEXT NOT NULL DEFAULT 'job',
              rating INTEGER,
              created_at TEXT NOT NULL DEFAULT (datetime('now')),
              UNIQUE(chapter_id, version)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_summary_versions_chapter "
            "ON summary_versions(chapter_id, version DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_summary_versions_novel "
            "ON summary_versions(novel_id, chapter_index)"
        )
    conn.commit()


def _apply_phase6_guarded(conn: sqlite3.Connection) -> None:
    """v10 step: Phase 6 library, collections, annotations FTS, guarded for partial fixtures."""
    if _table_exists(conn, "novels"):
        cols = {row[1] for row in conn.execute("PRAGMA table_info(novels)").fetchall()}
        if "status" not in cols:
            conn.execute("ALTER TABLE novels ADD COLUMN status TEXT NOT NULL DEFAULT 'reading'")
        if "sort_order" not in cols:
            conn.execute("ALTER TABLE novels ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
        if "tags" not in cols:
            conn.execute("ALTER TABLE novels ADD COLUMN tags TEXT NOT NULL DEFAULT '[]'")
    if _table_exists(conn, "chapters"):
        cols = {row[1] for row in conn.execute("PRAGMA table_info(chapters)").fetchall()}
        if "is_read" not in cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN is_read INTEGER NOT NULL DEFAULT 0")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS collections (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          name TEXT NOT NULL UNIQUE,
          description TEXT,
          sort_order INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    if _table_exists(conn, "novels"):
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS novel_collections (
              novel_id INTEGER NOT NULL REFERENCES novels(id) ON DELETE CASCADE,
              collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
              PRIMARY KEY (novel_id, collection_id)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_novel_collections_collection ON novel_collections(collection_id)"
        )
    if _table_exists(conn, "reader_annotations"):
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS annotations_fts USING fts5(
              excerpt,
              note,
              content='reader_annotations',
              content_rowid='id'
            )
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS annotations_fts_ai AFTER INSERT ON reader_annotations BEGIN
              INSERT INTO annotations_fts(rowid, excerpt, note)
              VALUES (new.id, COALESCE(new.excerpt, ''), COALESCE(new.note, ''));
            END
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS annotations_fts_ad AFTER DELETE ON reader_annotations BEGIN
              INSERT INTO annotations_fts(annotations_fts, rowid, excerpt, note)
              VALUES ('delete', old.id, COALESCE(old.excerpt, ''), COALESCE(old.note, ''));
            END
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS annotations_fts_au AFTER UPDATE ON reader_annotations BEGIN
              INSERT INTO annotations_fts(annotations_fts, rowid, excerpt, note)
              VALUES ('delete', old.id, COALESCE(old.excerpt, ''), COALESCE(old.note, ''));
              INSERT INTO annotations_fts(rowid, excerpt, note)
              VALUES (new.id, COALESCE(new.excerpt, ''), COALESCE(new.note, ''));
            END
            """
        )
        conn.execute(
            "INSERT OR IGNORE INTO annotations_fts(rowid, excerpt, note) "
            "SELECT id, COALESCE(excerpt, ''), COALESCE(note, '') FROM reader_annotations"
        )
    conn.commit()


def run_migrations(
    conn: sqlite3.Connection,
    migrations_dir: Optional[Path] = None,
    *,
    max_supported_version: Optional[int] = None,
) -> int:
    """Apply pending forward-only numbered ``.sql`` migrations to ``conn``.

    Records every applied migration in ``schema_version`` and stamps
    ``PRAGMA user_version``. Returns the resulting schema version.
    """
    migrations = discover_migrations(migrations_dir)
    highest_available = max((ver for ver, _, _ in migrations), default=SCHEMA_VERSION)
    ceiling = (
        max_supported_version
        if max_supported_version is not None
        else max(SCHEMA_VERSION, highest_available)
    )

    user_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    recorded_version = 0
    if _table_exists(conn, "schema_version"):
        row = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version").fetchone()
        recorded_version = int(row[0]) if row is not None else 0

    current_version = max(user_version, recorded_version)
    if current_version > ceiling:
        raise RuntimeError(
            f"Database was created by a newer schema version "
            f"({current_version} > {ceiling}); refusing to open it with this build."
        )

    if current_version > 0:
        _backfill_schema_version(conn, current_version, migrations)

    for version, name, sql_path in migrations:
        if version <= current_version:
            continue
        sql_bytes = sql_path.read_bytes()
        checksum = hashlib.sha256(sql_bytes).hexdigest()
        sql_text = sql_bytes.decode("utf-8")

        # Partial legacy test fixtures may omit reading_progress (v3), jobs (v4),
        # or novels/chapters (v6).
        if version == 3 and not _table_exists(conn, "reading_progress"):
            for step in MIGRATIONS[2]:
                if callable(step):
                    step(conn)
                else:
                    conn.execute(step)
            conn.commit()
        elif version == 4 and not _table_exists(conn, "jobs"):
            _add_jobs_origin(conn)
        elif version == 6 and (not _table_exists(conn, "novels") or not _table_exists(conn, "chapters")):
            _apply_scraper_v2_guarded(conn)
        elif version == 8 and not _table_exists(conn, "jobs"):
            # Partial legacy fixture without a jobs table: nothing to add.
            _apply_durable_jobs_guarded(conn)
        elif version == 9 and name == "0009_summary_quality.sql":
            # Guarded: trimmed fixtures without novels/chapters still open.
            _apply_summary_quality_guarded(conn)
        elif version == 10 and name == "0010_phase6_library_search.sql":
            # Guarded: trimmed fixtures without novels/chapters still open.
            _apply_phase6_guarded(conn)
        elif version == 66 and name == "0066_clear_novel_preset_columns.sql":
            # Guarded: trimmed fixtures without novels still open.
            _clear_novel_preset_columns_guarded(conn)
        else:
            _execute_sql_atomic(conn, sql_text)

        conn.execute(_CREATE_SCHEMA_VERSION_SQL)
        conn.execute(
            "INSERT OR IGNORE INTO schema_version (version, name, checksum) VALUES (?, ?, ?)",
            (version, name, checksum),
        )
        conn.execute(f"PRAGMA user_version = {int(version)}")
        conn.commit()
        current_version = version
        logger.info("applied DB migration %s (version=%s)", name, version)

    return current_version


def init_db(
    db_path: Path | str,
    *,
    backup: bool = True,
    keep_backups: int = DEFAULT_BACKUP_KEEP,
) -> None:
    """Back up existing DB (keep last 5), apply schema once, and run migrations.

    Idempotent: reads ``PRAGMA user_version``; when it is 0 the frozen
    ``contracts/schema.sql`` script is executed first, then pending numbered
    SQL migrations in ``sidecar/db/migrations/`` are applied forward-only and
    recorded in ``schema_version``.
    """
    path = Path(db_path)
    if path.parent and not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)

    if backup:
        backup_database(path, keep=keep_backups)

    conn = connect(path)
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version == 0:
            schema_sql = get_schema_path().read_text(encoding="utf-8")
            conn.executescript(schema_sql)
        run_migrations(conn, max_supported_version=SCHEMA_VERSION)
    finally:
        conn.close()
