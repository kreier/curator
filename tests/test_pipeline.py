"""Unit and integration tests for the Curator pipeline."""

from __future__ import annotations

import json
import mailbox
import sqlite3
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path

from app.config import Settings
from app.dedup import find_near_duplicate, sha256_file, slugify, title_similarity
from app.frontmatter import (
    parse_frontmatter,
    render_frontmatter,
    validate_note_frontmatter,
    validate_raw_frontmatter,
)
from app.parsers import build_note_id, detect_source_type, parse_file
from app.pipeline import CuratorPipeline


class FrontmatterTests(unittest.TestCase):
    def test_parse_and_render_roundtrip(self) -> None:
        meta = {
            "id": "2026-06-18-hongsa-lignite-power-plant",
            "type": "fact",
            "title": "Hongsa Lignite Power Plant in Laos",
            "created": "2026-06-18T09:15:00+07:00",
            "source": "raw/archive/2026-06-18-laos-energy-hongsa-lignite.md",
            "status": "processed",
            "tags": ["laos", "energy"],
            "related": ["[[2026-06-18-lignite-coal-predrying-technology]]"],
            "supersedes": None,
            "superseded_by": None,
        }
        rendered = render_frontmatter(meta, "Body text here.")
        parsed_meta, body, err = parse_frontmatter(rendered)
        self.assertIsNone(err)
        self.assertEqual(parsed_meta["id"], meta["id"])
        self.assertEqual(body.strip(), "Body text here.")
        self.assertEqual(
            validate_note_frontmatter(
                parsed_meta,
                expected_id=meta["id"],
                relative_path=f"processed/topics/{meta['id']}.md",
            ),
            [],
        )

    def test_validate_catches_bad_folder_and_missing_fields(self) -> None:
        bad_meta = {
            "id": "wrong-id",
            "type": "travel",
            "title": "Trip",
            "created": "not-a-date",
            "status": "processed",
            "tags": [],
            "related": [],
        }
        errors = validate_note_frontmatter(
            bad_meta,
            expected_id="expected-id",
            relative_path="processed/topics/expected-id.md",
        )
        self.assertTrue(any("should live under processed/travel/" in e for e in errors))
        self.assertTrue(any("location" in e for e in errors))
        self.assertTrue(any("dates" in e for e in errors))
        self.assertTrue(any("does not match filename" in e for e in errors))
        self.assertTrue(any("ISO 8601" in e for e in errors))

    def test_validate_project_allows_null_repo(self) -> None:
        meta = {
            "id": "second-brain",
            "type": "project",
            "title": "Second Brain",
            "created": "2026-06-18T09:15:00+07:00",
            "status": "active",
            "repo": None,
            "tags": ["ai"],
            "related": [],
        }
        self.assertEqual(
            validate_note_frontmatter(
                meta,
                expected_id="second-brain",
                relative_path="processed/projects/second-brain.md",
            ),
            [],
        )

    def test_validate_raw_frontmatter_forbids_editorial_fields(self) -> None:
        errors = validate_raw_frontmatter(
            {"captured": "2026-06-18T09:15:00+07:00", "type": "fact", "tags": ["x"]}
        )
        self.assertTrue(any("must not include" in e for e in errors))


class DedupTests(unittest.TestCase):
    def test_slugify_and_similarity(self) -> None:
        self.assertEqual(slugify("Hongsa Lignite: Power Plant!"), "hongsa-lignite-power-plant")
        score = title_similarity(
            "2026-06-18-Hongsa Lignite Power Plant",
            "Hongsa Lignite Power Plant!",
        )
        self.assertEqual(score, 1.0)

    def test_find_near_duplicate(self) -> None:
        existing = [
            ("2026-06-18-hongsa-lignite-plant", "Hongsa Lignite Power Plant"),
            ("2026-07-02-goodharts-law", "Goodhart's Law"),
        ]
        match = find_near_duplicate("Hongsa Lignite Power Plants", existing, threshold=0.85)
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match[0], "2026-06-18-hongsa-lignite-plant")
        self.assertGreaterEqual(match[1], 0.85)
        self.assertIsNone(find_near_duplicate("Completely Different Topic", existing))


class ParserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_markdown_with_raw_frontmatter(self) -> None:
        md = self.root / "2026-06-18-laos-energy.md"
        md.write_text(
            "---\n"
            "captured: 2026-06-18T09:15:00+07:00\n"
            "source_type: llm-conversation\n"
            "platform: Claude\n"
            "raw_id: 2026-06-18-laos-energy\n"
            "---\n\n"
            "# Laos Energy Notes\n\nHongsa burns local lignite.\n",
            encoding="utf-8",
        )
        self.assertEqual(detect_source_type(md), "llm-conversation")
        records = parse_file(md)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].title, "Laos Energy Notes")
        self.assertEqual(records[0].raw_id, "2026-06-18-laos-energy")
        self.assertEqual(build_note_id(records[0]), "2026-06-18-laos-energy-notes")

    def test_whatsapp_chat_export(self) -> None:
        chat = self.root / "2026-07-01-whatsapp-team.txt"
        chat.write_text(
            "[01/07/2026, 09:10] Alice: Meeting moved to 10am.\n"
            "[01/07/2026, 09:12] Bob: Got it, thanks!\n",
            encoding="utf-8",
        )
        self.assertEqual(detect_source_type(chat), "chat-export")
        records = parse_file(chat)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].note_type, "log")
        self.assertEqual(records[0].platform, "WhatsApp")
        self.assertIn("Alice", records[0].body)
        self.assertIn("Bob", records[0].body)

    def test_eml_and_mbox_parsing(self) -> None:
        msg = EmailMessage()
        msg["Subject"] = "Quarterly Summary"
        msg["From"] = "alice@example.com"
        msg["To"] = "bob@example.com"
        msg["Date"] = "Wed, 18 Jun 2026 09:15:00 +0700"
        msg.set_content("All milestones completed on schedule.")

        eml = self.root / "summary.eml"
        eml.write_bytes(msg.as_bytes())
        self.assertEqual(detect_source_type(eml), "email-export")
        eml_records = parse_file(eml)
        self.assertEqual(len(eml_records), 1)
        self.assertEqual(eml_records[0].title, "Quarterly Summary")
        self.assertIn("All milestones completed", eml_records[0].body)

        mbox_path = self.root / "archive.mbox"
        mbox = mailbox.mbox(mbox_path)
        mbox.add(msg)
        mbox.flush()
        mbox.close()
        mbox_records = parse_file(mbox_path)
        self.assertEqual(len(mbox_records), 1)
        self.assertEqual(mbox_records[0].raw_id, "archive-0001")

    def test_json_and_sqlite_dump_parsing(self) -> None:
        json_file = self.root / "bildr_export.json"
        json_file.write_text(
            json.dumps(
                [
                    {"title": "Node A", "content": "First record"},
                    {"title": "Node B", "content": "Second record"},
                ]
            ),
            encoding="utf-8",
        )
        self.assertEqual(detect_source_type(json_file), "sqlite-dump")
        self.assertEqual(len(parse_file(json_file)), 2)

        db_file = self.root / "sample.sqlite"
        conn = sqlite3.connect(db_file)
        conn.execute("CREATE TABLE items (id INTEGER, title TEXT, body TEXT)")
        conn.execute("INSERT INTO items VALUES (1, 'Row One', 'Value one')")
        conn.commit()
        conn.close()
        self.assertEqual(detect_source_type(db_file), "sqlite-dump")
        db_records = parse_file(db_file)
        self.assertEqual(len(db_records), 1)
        self.assertEqual(db_records[0].title, "Row One")

        sql_file = self.root / "dump.sql"
        sql_file.write_text("INSERT INTO items VALUES (2, 'Row Two', 'Value two');", encoding="utf-8")
        self.assertEqual(len(parse_file(sql_file)), 1)


class PipelineIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.memory = Path(self.tmp.name) / "memory"
        self.settings = Settings(memory_path=self.memory)
        self.pipeline = CuratorPipeline(self.settings)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _drop_sample_note(self, name: str, title: str, body: str) -> Path:
        path = self.settings.inbox_path / name
        path.write_text(
            "---\n"
            "captured: 2026-06-18T09:15:00+07:00\n"
            "source_type: llm-conversation\n"
            "platform: Claude\n"
            f"raw_id: {Path(name).stem}\n"
            "---\n\n"
            f"# {title}\n\n{body}\n",
            encoding="utf-8",
        )
        return path

    def test_scan_dry_run_process_and_deduplication(self) -> None:
        sample = self._drop_sample_note(
            "2026-06-18-hongsa.md",
            "Hongsa Lignite Power Plant",
            "Mine-mouth lignite plant in Xayaburi province.",
        )
        original_hash = sha256_file(sample)

        scan_res = self.pipeline.scan()
        self.assertEqual(scan_res["count"], 1)
        self.assertEqual(scan_res["duplicates"], 0)

        dry = self.pipeline.process(dry_run=True)
        self.assertEqual(dry.status, "success")
        self.assertTrue(dry.dry_run)
        self.assertEqual(dry.notes_written, 1)
        self.assertTrue(sample.exists())

        run = self.pipeline.process(dry_run=False)
        self.assertEqual(run.status, "success")
        self.assertEqual(run.processed, 1)
        self.assertEqual(run.notes_written, 1)
        self.assertEqual(run.errors, 0)

        # Source file moved verbatim to raw/archive/
        self.assertFalse(sample.exists())
        archived = self.settings.archive_path / "2026-06-18-hongsa.md"
        self.assertTrue(archived.exists())
        self.assertEqual(sha256_file(archived), original_hash)

        # Normalized JSON artifact exists
        norm = self.settings.normalized_path / "2026-06-18-hongsa-lignite-power-plant.json"
        self.assertTrue(norm.exists())

        # Processed note passes frontmatter validation and links back to archive
        note_path = self.settings.processed_path / "topics" / "2026-06-18-hongsa-lignite-power-plant.md"
        self.assertTrue(note_path.exists())
        fm, _, err = parse_frontmatter(note_path.read_text(encoding="utf-8"))
        self.assertIsNone(err)
        self.assertEqual(fm["source"], "raw/archive/2026-06-18-hongsa.md")
        self.assertEqual(
            validate_note_frontmatter(
                fm,
                expected_id=note_path.stem,
                relative_path=f"processed/topics/{note_path.name}",
            ),
            [],
        )

        # SQLite records sources, raw_items, pipeline_runs
        counts = self.pipeline.db.count_records()
        self.assertEqual(counts["sources"], 1)
        self.assertEqual(counts["raw_items"], 1)
        self.assertEqual(counts["archived_items"], 1)
        self.assertEqual(counts["pipeline_runs"], 1)

        # Re-dropping exact duplicate is detected and skipped
        self._drop_sample_note(
            "2026-06-18-hongsa.md",
            "Hongsa Lignite Power Plant",
            "Mine-mouth lignite plant in Xayaburi province.",
        )
        dup_scan = self.pipeline.scan()
        self.assertEqual(dup_scan["duplicates"], 1)
        dup_run = self.pipeline.process(dry_run=False)
        self.assertEqual(dup_run.duplicates_skipped, 1)
        self.assertEqual(dup_run.notes_written, 0)

    def test_near_duplicate_is_cross_linked(self) -> None:
        self._drop_sample_note(
            "2026-06-18-first.md",
            "Goodhart's Law Overview",
            "When a measure becomes a target, it ceases to be a good measure.",
        )
        self.pipeline.process()

        self._drop_sample_note(
            "2026-06-19-second.md",
            "Goodhart's Law Overviews",
            "Follow-up note about incentive distortion.",
        )
        run2 = self.pipeline.process()
        self.assertEqual(len(run2.near_duplicates), 1)
        second_note = self.settings.processed_path / "topics" / "2026-06-18-goodhart-s-law-overviews.md"
        fm, _, err = parse_frontmatter(second_note.read_text(encoding="utf-8"))
        self.assertIsNone(err)
        self.assertIn("[[2026-06-18-goodhart-s-law-overview]]", fm["related"])

    def test_conflicting_archive_filename_preserves_both(self) -> None:
        self._drop_sample_note("dup-name.md", "First Title", "First body.")
        self.pipeline.process()

        self._drop_sample_note("dup-name.md", "Second Title", "Second body with different content.")
        run2 = self.pipeline.process()
        self.assertEqual(run2.processed, 1)
        archived_files = sorted(p.name for p in self.settings.archive_path.iterdir())
        self.assertEqual(len(archived_files), 2)
        self.assertIn("dup-name.md", archived_files)


if __name__ == "__main__":
    unittest.main()
