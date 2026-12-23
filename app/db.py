"""SQLite persistence matching kreier/second-brain docs/DATA_MODEL.md."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT PRIMARY KEY,
    source_type TEXT NOT NULL,
    label TEXT NOT NULL,
    account_identifier TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS raw_items (
    raw_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    file_path TEXT NOT NULL,
    word_count INTEGER DEFAULT 0,
    byte_size INTEGER DEFAULT 0,
    checksum_sha256 TEXT NOT NULL,
    captured_at TIMESTAMP,
    archived_at TIMESTAMP,
    FOREIGN KEY(source_id) REFERENCES sources(source_id)
);

CREATE INDEX IF NOT EXISTS idx_raw_items_checksum
    ON raw_items(checksum_sha256);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id TEXT PRIMARY KEY,
    stage TEXT NOT NULL,
    started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMP,
    status TEXT NOT NULL,
    items_in INTEGER DEFAULT 0,
    items_out INTEGER DEFAULT 0,
    words_in INTEGER DEFAULT 0,
    words_out INTEGER DEFAULT 0,
    error_message TEXT
);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class CuratorDB:
    """Thin SQLite wrapper for sources, raw_items, and pipeline_runs."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)

    def ensure_source(
        self,
        source_id: str,
        source_type: str,
        label: str,
        account_identifier: str | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO sources
                    (source_id, source_type, label, account_identifier)
                VALUES (?, ?, ?, ?)
                """,
                (source_id, source_type, label, account_identifier),
            )

    def find_raw_by_checksum(self, checksum_sha256: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM raw_items WHERE checksum_sha256 = ? LIMIT 1",
                (checksum_sha256,),
            ).fetchone()
            return dict(row) if row else None

    def find_raw_by_id(self, raw_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM raw_items WHERE raw_id = ? LIMIT 1",
                (raw_id,),
            ).fetchone()
            return dict(row) if row else None

    def upsert_raw_item(
        self,
        raw_id: str,
        source_id: str,
        file_path: str,
        word_count: int,
        byte_size: int,
        checksum_sha256: str,
        captured_at: str | None = None,
        archived_at: str | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO raw_items
                    (raw_id, source_id, file_path, word_count, byte_size,
                     checksum_sha256, captured_at, archived_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(raw_id) DO UPDATE SET
                    file_path = excluded.file_path,
                    word_count = excluded.word_count,
                    byte_size = excluded.byte_size,
                    checksum_sha256 = excluded.checksum_sha256,
                    captured_at = COALESCE(excluded.captured_at, raw_items.captured_at),
                    archived_at = COALESCE(excluded.archived_at, raw_items.archived_at)
                """,
                (
                    raw_id,
                    source_id,
                    file_path,
                    word_count,
                    byte_size,
                    checksum_sha256,
                    captured_at,
                    archived_at,
                ),
            )

    def start_run(self, run_id: str, stage: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO pipeline_runs (run_id, stage, started_at, status)
                VALUES (?, ?, ?, 'running')
                """,
                (run_id, stage, utc_now_iso()),
            )

    def finish_run(
        self,
        run_id: str,
        status: str,
        items_in: int,
        items_out: int,
        words_in: int,
        words_out: int,
        error_message: str | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE pipeline_runs
                SET finished_at = ?,
                    status = ?,
                    items_in = ?,
                    items_out = ?,
                    words_in = ?,
                    words_out = ?,
                    error_message = ?
                WHERE run_id = ?
                """,
                (
                    utc_now_iso(),
                    status,
                    items_in,
                    items_out,
                    words_in,
                    words_out,
                    error_message,
                    run_id,
                ),
            )

    def get_last_run(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM pipeline_runs ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
            return dict(row) if row else None

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM pipeline_runs ORDER BY started_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_sources(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sources ORDER BY created_at DESC, source_id ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def list_raw_items(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM raw_items ORDER BY rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def count_records(self) -> dict[str, int]:
        with self.connect() as conn:
            sources = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
            raw_items = conn.execute("SELECT COUNT(*) FROM raw_items").fetchone()[0]
            archived = conn.execute(
                "SELECT COUNT(*) FROM raw_items WHERE archived_at IS NOT NULL"
            ).fetchone()[0]
            runs = conn.execute("SELECT COUNT(*) FROM pipeline_runs").fetchone()[0]
            return {
                "sources": int(sources),
                "raw_items": int(raw_items),
                "archived_items": int(archived),
                "pipeline_runs": int(runs),
            }
