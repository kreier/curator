"""YAML frontmatter parsing, rendering, and validation.

Strictly aligned with kreier/second-brain/frontmatter.md (schema_version: 1).
"""

from __future__ import annotations

import re
from typing import Any

import yaml

SCHEMA_VERSION = 1

TYPE_FOLDERS: dict[str, str] = {
    "log": "processed/logs",
    "fact": "processed/topics",
    "project": "processed/projects",
    "idea": "processed/ideas",
    "travel": "processed/travel",
}

MUTABLE_TYPES = {"project", "idea", "travel"}
IMMUTABLE_TYPES = {"log", "fact"}

COMMON_REQUIRED = ["id", "type", "title", "created", "status", "tags", "related"]

TYPE_SPECIFIC_REQUIRED: dict[str, list[str]] = {
    "project": ["status", "repo"],
    "travel": ["location", "dates"],
}

VALID_STATUSES = {"draft", "processed", "archived", "active", "paused", "done"}

RAW_SOURCE_TYPES = {
    "llm-conversation",
    "voice-transcript",
    "chat-export",
    "email-export",
    "note",
    "sqlite-dump",
}

ISO_DATE_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}([+-]\d{2}:\d{2}|Z)?)?$"
)


def parse_frontmatter(text: str) -> tuple[dict[str, Any] | None, str, str | None]:
    """Split a Markdown string into (frontmatter_dict, body, error_message)."""
    if not text.startswith("---"):
        return None, text, None

    parts = text.split("---", 2)
    if len(parts) < 3:
        return None, text, "malformed frontmatter block (missing closing '---')"

    raw_yaml = parts[1]
    body = parts[2].lstrip("\r\n")
    try:
        parsed = yaml.safe_load(raw_yaml)
    except yaml.YAMLError as exc:
        return None, text, f"invalid YAML: {exc}"

    if parsed is None:
        return {}, body, None
    if not isinstance(parsed, dict):
        return None, text, "frontmatter did not parse to a mapping"

    return parsed, body, None


def render_frontmatter(meta: dict[str, Any], body: str) -> str:
    """Serialize frontmatter mapping and Markdown body to canonical text."""
    dumped = yaml.safe_dump(
        meta,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    ).strip()
    clean_body = body.strip()
    if clean_body:
        return f"---\n{dumped}\n---\n\n{clean_body}\n"
    return f"---\n{dumped}\n---\n"


def validate_note_frontmatter(
    meta: dict[str, Any],
    expected_id: str | None = None,
    relative_path: str | None = None,
) -> list[str]:
    """Validate processed note frontmatter against frontmatter.md schema v1."""
    errors: list[str] = []

    note_type = meta.get("type")
    if not note_type:
        errors.append("missing required field: type")
    elif note_type not in TYPE_FOLDERS:
        errors.append(
            f"unknown type '{note_type}', expected one of {sorted(TYPE_FOLDERS)}"
        )
    elif relative_path is not None:
        expected_folder = TYPE_FOLDERS[note_type]
        norm_path = relative_path.replace("\\", "/")
        if f"/{expected_folder}/" not in f"/{norm_path}":
            errors.append(
                f"type '{note_type}' should live under {expected_folder}/, "
                f"found at {norm_path}"
            )

    for field in COMMON_REQUIRED:
        value = meta.get(field)
        if field not in meta or value is None or value == "":
            # Allow empty lists for tags/related only if explicitly present as list
            if field in ("tags", "related") and isinstance(value, list):
                continue
            errors.append(f"missing required field: {field}")

    if note_type in TYPE_SPECIFIC_REQUIRED:
        for field in TYPE_SPECIFIC_REQUIRED[note_type]:
            if field not in meta or meta.get(field) is None or meta.get(field) == "":
                # project.repo is nullable per frontmatter.md spec
                if note_type == "project" and field == "repo" and field in meta:
                    continue
                errors.append(
                    f"missing required field for type '{note_type}': {field}"
                )

    if expected_id is not None and meta.get("id") is not None:
        if str(meta["id"]) != expected_id:
            errors.append(
                f"id '{meta['id']}' does not match filename '{expected_id}'"
            )

    for date_field in ("created", "updated"):
        val = meta.get(date_field)
        if isinstance(val, str) and not ISO_DATE_RE.match(val):
            errors.append(
                f"{date_field} '{val}' is not ISO 8601 (YYYY-MM-DD or full timestamp)"
            )

    if "status" in meta and meta["status"] is not None:
        if meta["status"] not in VALID_STATUSES:
            errors.append(
                f"unknown status '{meta['status']}', expected one of {sorted(VALID_STATUSES)}"
            )

    if note_type in IMMUTABLE_TYPES:
        supersedes = meta.get("supersedes")
        if supersedes not in (None, "null") and not isinstance(supersedes, str):
            errors.append("supersedes should be null or a note id string")

    return errors


def validate_raw_frontmatter(meta: dict[str, Any]) -> list[str]:
    """Validate optional raw material frontmatter."""
    errors: list[str] = []
    forbidden = {"type", "tags", "related"} & set(meta.keys())
    if forbidden:
        errors.append(
            f"raw frontmatter must not include processed fields: {sorted(forbidden)}"
        )

    captured = meta.get("captured")
    if isinstance(captured, str) and not ISO_DATE_RE.match(captured):
        errors.append(f"captured '{captured}' is not ISO 8601")

    return errors
