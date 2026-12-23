"""Deterministic RAW -> NORMALIZED -> CURATED pipeline orchestration."""

from __future__ import annotations

import json
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.config import Settings
from app.db import CuratorDB, utc_now_iso
from app.dedup import find_near_duplicate, sha256_file
from app.frontmatter import (
    TYPE_FOLDERS,
    parse_frontmatter,
    render_frontmatter,
    validate_note_frontmatter,
)
from app.parsers import ParsedRecord, build_note_id, detect_source_type, parse_file


@dataclass
class PipelineResult:
    """Summary returned by POST /api/curator/process."""

    run_id: str
    status: str
    dry_run: bool
    processed: int = 0
    notes_written: int = 0
    duplicates_skipped: int = 0
    errors: int = 0
    error_messages: list[str] = field(default_factory=list)
    created_notes: list[str] = field(default_factory=list)
    archived_files: list[str] = field(default_factory=list)
    near_duplicates: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "dry_run": self.dry_run,
            "processed": self.processed,
            "notes_written": self.notes_written,
            "duplicates_skipped": self.duplicates_skipped,
            "errors": self.errors,
            "error_messages": self.error_messages,
            "created_notes": self.created_notes,
            "archived_files": self.archived_files,
            "near_duplicates": self.near_duplicates,
        }


class CuratorPipeline:
    """Manages scanning, normalizing, validating, deduplicating, and archiving."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.settings.ensure_directories()
        self.db = CuratorDB(self.settings.db_path)

    def _inbox_files(self) -> list[Path]:
        if not self.settings.inbox_path.exists():
            return []
        return sorted(
            p
            for p in self.settings.inbox_path.iterdir()
            if p.is_file() and p.name != ".gitkeep"
        )

    def _existing_note_titles(self) -> list[tuple[str, str]]:
        entries: list[tuple[str, str]] = []
        if not self.settings.processed_path.exists():
            return entries
        for md_file in sorted(self.settings.processed_path.rglob("*.md")):
            if md_file.name == ".gitkeep":
                continue
            try:
                fm, _, _ = parse_frontmatter(md_file.read_text(encoding="utf-8"))
            except OSError:
                continue
            if fm and fm.get("id") and fm.get("title"):
                entries.append((str(fm["id"]), str(fm["title"])))
        return entries

    def _unique_archive_target(self, filename: str, checksum: str) -> Path:
        candidate = self.settings.archive_path / filename
        if not candidate.exists():
            return candidate
        if sha256_file(candidate) == checksum:
            return candidate
        stem = candidate.stem
        suffix = candidate.suffix
        short_hash = checksum[:8]
        return self.settings.archive_path / f"{stem}-{short_hash}{suffix}"

    def _write_normalized_artifact(
        self,
        record: ParsedRecord,
        note_id: str,
        source_rel: str,
        checksum: str,
    ) -> Path:
        norm_file = self.settings.normalized_path / f"{note_id}.json"
        payload = {
            "raw_id": record.raw_id,
            "note_id": note_id,
            "title": record.title,
            "source_type": record.source_type,
            "platform": record.platform,
            "captured_at": record.captured_at,
            "source": source_rel,
            "checksum_sha256": checksum,
            "word_count": record.word_count,
            "body": record.body,
        }
        norm_file.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return norm_file

    def _build_note_metadata(
        self,
        record: ParsedRecord,
        note_id: str,
        source_rel: str,
        related: list[str],
    ) -> dict[str, Any]:
        meta: dict[str, Any] = {
            "id": note_id,
            "type": record.note_type,
            "title": record.title,
            "created": record.captured_at,
            "source": source_rel,
            "status": "processed",
            "tags": sorted(set(record.tags)),
            "related": related,
            "supersedes": None,
            "superseded_by": None,
        }
        if record.note_type == "project":
            meta["status"] = "active"
            meta["repo"] = None
        if record.note_type == "travel":
            meta["location"] = record.extra.get("location", "unknown")
            meta["dates"] = record.extra.get("dates", record.captured_at[:10])
        return meta

    def status(self) -> dict[str, Any]:
        inbox_count = len(self._inbox_files())
        archive_count = (
            len(
                [
                    f
                    for f in self.settings.archive_path.iterdir()
                    if f.is_file() and f.name != ".gitkeep"
                ]
            )
            if self.settings.archive_path.exists()
            else 0
        )
        curated_count = (
            len(
                [
                    f
                    for f in self.settings.processed_path.rglob("*.md")
                    if f.name != ".gitkeep"
                ]
            )
            if self.settings.processed_path.exists()
            else 0
        )
        last_run = self.db.get_last_run()
        return {
            "service": self.settings.service_name,
            "version": self.settings.version,
            "inbox_items": inbox_count,
            "archived_sources": archive_count,
            "curated_notes": curated_count,
            "status": last_run["status"] if last_run and last_run["status"] == "running" else "idle",
            "last_run": last_run,
            "counts": self.db.count_records(),
        }

    def scan(self) -> dict[str, Any]:
        """Scan raw/inbox/ and catalog discovered files in SQLite."""
        self.settings.ensure_directories()
        discovered: list[dict[str, Any]] = []
        duplicates = 0

        for path in self._inbox_files():
            checksum = sha256_file(path)
            source_type = detect_source_type(path)
            byte_size = path.stat().st_size
            existing = self.db.find_raw_by_checksum(checksum)
            is_dup = existing is not None and existing["archived_at"] is not None
            if is_dup:
                duplicates += 1

            source_id = f"inbox:{source_type}"
            self.db.ensure_source(
                source_id=source_id,
                source_type=source_type,
                label=f"Inbox ({source_type})",
            )
            rel_path = f"raw/inbox/{path.name}"
            text_words = 0
            if path.suffix.lower() in {".md", ".txt", ".eml", ".sql"}:
                text_words = len(path.read_text(encoding="utf-8", errors="replace").split())

            if not is_dup:
                self.db.upsert_raw_item(
                    raw_id=path.stem,
                    source_id=source_id,
                    file_path=rel_path,
                    word_count=text_words,
                    byte_size=byte_size,
                    checksum_sha256=checksum,
                )

            discovered.append(
                {
                    "filename": path.name,
                    "raw_id": path.stem,
                    "source_type": source_type,
                    "byte_size": byte_size,
                    "checksum_sha256": checksum,
                    "duplicate": is_dup,
                }
            )

        return {
            "status": "scanned",
            "found_files": [d["filename"] for d in discovered],
            "count": len(discovered),
            "duplicates": duplicates,
            "items": discovered,
        }

    def process(self, batch_size: int = 50, dry_run: bool = False) -> PipelineResult:
        """Execute deterministic RAW -> NORMALIZED -> CURATED pipeline."""
        self.settings.ensure_directories()
        run_id = f"run-{uuid.uuid4().hex[:12]}"
        result = PipelineResult(run_id=run_id, status="running", dry_run=dry_run)

        files = self._inbox_files()[: max(1, batch_size)]
        words_in = 0
        words_out = 0
        existing_titles = self._existing_note_titles()

        if not dry_run:
            self.db.start_run(run_id=run_id, stage="curate")

        for path in files:
            try:
                checksum = sha256_file(path)
                existing = self.db.find_raw_by_checksum(checksum)
                if existing is not None and existing["archived_at"] is not None:
                    result.duplicates_skipped += 1
                    continue

                records = parse_file(path)
                if not records:
                    continue

                source_type = records[0].source_type
                source_id = f"inbox:{source_type}"
                archive_target = self._unique_archive_target(path.name, checksum)
                source_rel = f"raw/archive/{archive_target.name}"

                file_words = sum(r.word_count for r in records)
                words_in += file_words

                for record in records:
                    note_id = build_note_id(record)
                    folder = TYPE_FOLDERS.get(record.note_type, "processed/topics")
                    note_path = self.settings.memory_path / folder / f"{note_id}.md"

                    related: list[str] = []
                    near_dup = find_near_duplicate(
                        record.title,
                        existing_titles,
                        threshold=self.settings.similarity_threshold,
                    )
                    if near_dup is not None:
                        dup_id, score = near_dup
                        related.append(f"[[{dup_id}]]")
                        result.near_duplicates.append(
                            {
                                "note_id": note_id,
                                "matches": dup_id,
                                "similarity": score,
                            }
                        )

                    meta = self._build_note_metadata(
                        record=record,
                        note_id=note_id,
                        source_rel=source_rel,
                        related=related,
                    )
                    rel_note_path = f"{folder}/{note_id}.md"
                    validation_errors = validate_note_frontmatter(
                        meta,
                        expected_id=note_id,
                        relative_path=rel_note_path,
                    )
                    if validation_errors:
                        raise ValueError(
                            f"Frontmatter validation failed for {note_id}: "
                            + "; ".join(validation_errors)
                        )

                    words_out += record.word_count
                    result.created_notes.append(rel_note_path)
                    existing_titles.append((note_id, record.title))

                    if not dry_run:
                        self._write_normalized_artifact(
                            record=record,
                            note_id=note_id,
                            source_rel=source_rel,
                            checksum=checksum,
                        )
                        note_path.parent.mkdir(parents=True, exist_ok=True)
                        note_path.write_text(
                            render_frontmatter(meta, record.body),
                            encoding="utf-8",
                        )

                    result.notes_written += 1

                if not dry_run:
                    self.db.ensure_source(
                        source_id=source_id,
                        source_type=source_type,
                        label=f"Inbox ({source_type})",
                    )
                    shutil.move(str(path), str(archive_target))
                    self.db.upsert_raw_item(
                        raw_id=records[0].raw_id,
                        source_id=source_id,
                        file_path=source_rel,
                        word_count=file_words,
                        byte_size=archive_target.stat().st_size,
                        checksum_sha256=checksum,
                        captured_at=records[0].captured_at,
                        archived_at=utc_now_iso(),
                    )

                result.archived_files.append(source_rel)
                result.processed += 1

            except Exception as exc:
                result.errors += 1
                result.error_messages.append(f"{path.name}: {exc}")

        result.status = "success" if result.errors == 0 else "failed"
        if not dry_run:
            self.db.finish_run(
                run_id=run_id,
                status=result.status,
                items_in=len(files),
                items_out=result.notes_written,
                words_in=words_in,
                words_out=words_out,
                error_message="; ".join(result.error_messages) if result.error_messages else None,
            )

        return result
