"""Multi-source parsers for raw/inbox/ files.

Supports:
- Markdown notes & voice/audio transcripts (.md, .txt)
- Email exports (.eml, .mbox, .json)
- WhatsApp & Viber chat export logs (.txt)
- SQLite table dumps (.db, .sqlite, .sqlite3, .sql, .json)
"""

from __future__ import annotations

import email
import json
import mailbox
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from email import policy
from pathlib import Path
from typing import Any

from app.dedup import slugify
from app.frontmatter import parse_frontmatter

WHATSAPP_LINE_RE = re.compile(
    r"^\[?(\d{1,2}[./-]\d{1,2}[./-]\d{2,4})[, ]+\s*(\d{1,2}:\d{2}(?::\d{2})?(?:\s*[APap][Mm])?)\]?\s*[-–]?\s*([^:]+):\s*(.*)$"
)
HEADING_RE = re.compile(r"^#\s+(.+)$", re.MULTILINE)
DATE_STEM_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
WORD_RE = re.compile(r"\S+")


@dataclass
class ParsedRecord:
    """A single normalized record extracted from a raw source file."""

    title: str
    body: str
    note_type: str = "fact"
    source_type: str = "note"
    platform: str | None = None
    captured_at: str = ""
    raw_id: str = ""
    tags: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def word_count(self) -> int:
        return len(WORD_RE.findall(self.body))


def _iso_from_mtime(path: Path) -> str:
    stat = path.stat()
    dt = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
    return dt.isoformat(timespec="seconds")


def _date_prefix(iso_ts: str) -> str:
    match = DATE_STEM_RE.match(iso_ts)
    return match.group(1) if match else datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _extract_title(body: str, fallback: str) -> str:
    match = HEADING_RE.search(body)
    if match:
        return match.group(1).strip()
    cleaned = DATE_STEM_RE.sub("", fallback).lstrip("-_ ").replace("-", " ").replace("_", " ")
    return cleaned.strip().title() if cleaned.strip() else fallback


def _is_chat_export(text: str) -> bool:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()][:20]
    if not lines:
        return False
    hits = sum(1 for ln in lines if WHATSAPP_LINE_RE.match(ln))
    return hits >= 2 or (len(lines) == 1 and hits == 1)


def _strip_noise(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def detect_source_type(path: Path) -> str:
    """Classify a raw file path into a canonical source_type."""
    suffix = path.suffix.lower()
    if suffix == ".eml" or suffix == ".mbox":
        return "email-export"
    if suffix in {".db", ".sqlite", ".sqlite3", ".sql"}:
        return "sqlite-dump"
    if suffix == ".json":
        try:
            payload = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(payload, dict) and {"subject", "from"} <= set(payload.keys()):
                return "email-export"
            if isinstance(payload, list) and payload and isinstance(payload[0], dict):
                if {"subject", "from"} <= set(payload[0].keys()):
                    return "email-export"
                return "sqlite-dump"
        except Exception:
            return "note"
        return "sqlite-dump"
    if suffix == ".txt":
        sample = path.read_text(encoding="utf-8", errors="replace")[:4096]
        if _is_chat_export(sample):
            return "chat-export"
        if "transcript" in path.stem.lower() or "voice" in path.stem.lower():
            return "voice-transcript"
        return "note"
    if suffix == ".md":
        text = path.read_text(encoding="utf-8", errors="replace")
        fm, _, _ = parse_frontmatter(text)
        if fm and fm.get("source_type"):
            return str(fm["source_type"])
        return "note"
    return "note"


def parse_file(path: Path) -> list[ParsedRecord]:
    """Parse a raw inbox file into one or more normalized ParsedRecord objects."""
    suffix = path.suffix.lower()
    if suffix == ".md":
        return _parse_markdown(path)
    if suffix == ".txt":
        return _parse_text(path)
    if suffix == ".eml":
        return _parse_eml(path)
    if suffix == ".mbox":
        return _parse_mbox(path)
    if suffix == ".json":
        return _parse_json(path)
    if suffix in {".db", ".sqlite", ".sqlite3"}:
        return _parse_sqlite_db(path)
    if suffix == ".sql":
        return _parse_sql_dump(path)
    return _parse_markdown(path)


def _normalize_timestamp(value: Any, fallback: str) -> str:
    if value is None or value == "":
        return fallback
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _parse_markdown(path: Path) -> list[ParsedRecord]:
    raw_text = path.read_text(encoding="utf-8", errors="replace")
    fm, body, _ = parse_frontmatter(raw_text)
    meta = fm or {}
    clean_body = _strip_noise(body)

    captured = _normalize_timestamp(meta.get("captured"), _iso_from_mtime(path))
    raw_id = str(meta.get("raw_id") or path.stem)
    source_type = str(meta.get("source_type") or "note")
    platform = str(meta["platform"]) if meta.get("platform") else None
    title = str(meta.get("title") or _extract_title(clean_body, path.stem))

    tags: list[str] = []
    if source_type and source_type != "note":
        tags.append(slugify(source_type))
    if platform:
        tags.append(slugify(platform))

    return [
        ParsedRecord(
            title=title,
            body=clean_body,
            note_type="fact",
            source_type=source_type,
            platform=platform,
            captured_at=captured,
            raw_id=raw_id,
            tags=tags,
        )
    ]


def _parse_text(path: Path) -> list[ParsedRecord]:
    text = _strip_noise(path.read_text(encoding="utf-8", errors="replace"))
    captured = _iso_from_mtime(path)

    if _is_chat_export(text):
        participants: set[str] = set()
        formatted_lines: list[str] = []
        for line in text.splitlines():
            match = WHATSAPP_LINE_RE.match(line.strip())
            if match:
                date_part, time_part, sender, message = match.groups()
                sender = sender.strip()
                participants.add(sender)
                formatted_lines.append(
                    f"- **{date_part} {time_part} — {sender}**: {message.strip()}"
                )
            elif line.strip():
                formatted_lines.append(f"  {line.strip()}")

        platform = "Viber" if "viber" in path.stem.lower() else "WhatsApp"
        title = _extract_title("", path.stem)
        body = (
            f"Participants: {', '.join(sorted(participants))}\n\n"
            + "\n".join(formatted_lines)
        )
        return [
            ParsedRecord(
                title=title,
                body=body,
                note_type="log",
                source_type="chat-export",
                platform=platform,
                captured_at=captured,
                raw_id=path.stem,
                tags=[slugify(platform), "chat"],
            )
        ]

    source_type = (
        "voice-transcript"
        if ("transcript" in path.stem.lower() or "voice" in path.stem.lower())
        else "note"
    )
    return [
        ParsedRecord(
            title=_extract_title(text, path.stem),
            body=text,
            note_type="fact",
            source_type=source_type,
            captured_at=captured,
            raw_id=path.stem,
            tags=[slugify(source_type)] if source_type != "note" else [],
        )
    ]


def _email_message_to_record(
    msg: email.message.Message,
    raw_id: str,
    fallback_ts: str,
) -> ParsedRecord:
    subject = str(msg.get("Subject") or raw_id).strip()
    sender = str(msg.get("From") or "unknown").strip()
    recipient = str(msg.get("To") or "").strip()
    date_header = msg.get("Date")
    captured = fallback_ts
    if date_header:
        try:
            dt = email.utils.parsedate_to_datetime(str(date_header))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            captured = dt.isoformat(timespec="seconds")
        except Exception:
            pass

    body_text = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                payload = part.get_payload(decode=True)
                if payload:
                    body_text += payload.decode(
                        part.get_content_charset() or "utf-8",
                        errors="replace",
                    )
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            body_text = payload.decode(
                msg.get_content_charset() or "utf-8",
                errors="replace",
            )
        else:
            body_text = str(msg.get_payload() or "")

    header_lines = [f"- **From**: {sender}"]
    if recipient:
        header_lines.append(f"- **To**: {recipient}")
    header_lines.append(f"- **Date**: {captured}")
    body = "\n".join(header_lines) + "\n\n" + _strip_noise(body_text)

    return ParsedRecord(
        title=subject,
        body=body,
        note_type="fact",
        source_type="email-export",
        platform="email",
        captured_at=captured,
        raw_id=raw_id,
        tags=["email"],
    )


def _parse_eml(path: Path) -> list[ParsedRecord]:
    data = path.read_bytes()
    msg = email.message_from_bytes(data, policy=policy.default)
    return [_email_message_to_record(msg, path.stem, _iso_from_mtime(path))]


def _parse_mbox(path: Path) -> list[ParsedRecord]:
    records: list[ParsedRecord] = []
    fallback_ts = _iso_from_mtime(path)
    mbox = mailbox.mbox(path)
    try:
        for idx, msg in enumerate(mbox, start=1):
            records.append(
                _email_message_to_record(msg, f"{path.stem}-{idx:04d}", fallback_ts)
            )
    finally:
        mbox.close()
    return records


def _parse_json(path: Path) -> list[ParsedRecord]:
    captured = _iso_from_mtime(path)
    payload = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    items: list[dict[str, Any]]
    if isinstance(payload, list):
        items = [x for x in payload if isinstance(x, dict)]
    elif isinstance(payload, dict):
        items = [payload]
    else:
        return [
            ParsedRecord(
                title=_extract_title("", path.stem),
                body=json.dumps(payload, indent=2),
                source_type="sqlite-dump",
                captured_at=captured,
                raw_id=path.stem,
                tags=["json"],
            )
        ]

    records: list[ParsedRecord] = []
    for idx, item in enumerate(items, start=1):
        is_email = {"subject", "from"} <= set(item.keys())
        title = str(
            item.get("subject")
            or item.get("title")
            or item.get("name")
            or f"{path.stem} #{idx}"
        ).strip()
        ts = str(item.get("captured") or item.get("date") or item.get("created_at") or captured)

        if is_email:
            body = (
                f"- **From**: {item.get('from', 'unknown')}\n"
                f"- **To**: {item.get('to', '')}\n"
                f"- **Date**: {ts}\n\n"
                + _strip_noise(str(item.get("body") or item.get("text") or ""))
            )
            source_type = "email-export"
            tags = ["email"]
        else:
            content = item.get("body") or item.get("content") or item.get("text")
            if isinstance(content, str) and content.strip():
                body = _strip_noise(content)
            else:
                body = "\n".join(f"- **{k}**: {v}" for k, v in item.items())
            source_type = "sqlite-dump"
            tags = ["database"]

        records.append(
            ParsedRecord(
                title=title,
                body=body,
                note_type="fact",
                source_type=source_type,
                platform=str(item.get("platform") or ("email" if is_email else "json")),
                captured_at=ts,
                raw_id=path.stem if len(items) == 1 else f"{path.stem}-{idx:04d}",
                tags=tags,
            )
        )
    return records


def _parse_sqlite_db(path: Path) -> list[ParsedRecord]:
    captured = _iso_from_mtime(path)
    records: list[ParsedRecord] = []
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        ]
        for table in tables:
            rows = conn.execute(f'SELECT * FROM "{table}"').fetchall()
            for idx, row in enumerate(rows, start=1):
                mapping = dict(row)
                title = str(
                    mapping.get("title")
                    or mapping.get("name")
                    or f"{table} row {idx}"
                ).strip()
                body = "\n".join(f"- **{k}**: {v}" for k, v in mapping.items())
                records.append(
                    ParsedRecord(
                        title=title,
                        body=body,
                        note_type="fact",
                        source_type="sqlite-dump",
                        platform="sqlite",
                        captured_at=str(mapping.get("created_at") or captured),
                        raw_id=f"{path.stem}-{slugify(table)}-{idx:04d}",
                        tags=["database", slugify(table)],
                    )
                )
    finally:
        conn.close()
    return records


def _parse_sql_dump(path: Path) -> list[ParsedRecord]:
    text = _strip_noise(path.read_text(encoding="utf-8", errors="replace"))
    return [
        ParsedRecord(
            title=_extract_title("", path.stem),
            body=f"```sql\n{text}\n```",
            note_type="fact",
            source_type="sqlite-dump",
            platform="sql",
            captured_at=_iso_from_mtime(path),
            raw_id=path.stem,
            tags=["database", "sql"],
        )
    ]


def build_note_id(record: ParsedRecord) -> str:
    """Create a stable note id matching YYYY-MM-DD-slug convention."""
    date_part = _date_prefix(record.captured_at)
    return f"{date_part}-{slugify(record.title)}"
