"""Content hashing and entity/title deduplication helpers."""

from __future__ import annotations

import hashlib
import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable

SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
DATE_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-")


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    """Compute SHA-256 hex digest of a UTF-8 string."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def slugify(value: str, max_length: int = 80) -> str:
    """Convert arbitrary text into a lowercase kebab-case slug."""
    lowered = value.strip().lower()
    slug = SLUG_NON_ALNUM_RE.sub("-", lowered).strip("-")
    if not slug:
        slug = "untitled"
    return slug[:max_length].rstrip("-")


def normalize_title(title: str) -> str:
    """Normalize a title or alias for fuzzy comparison."""
    stripped = DATE_PREFIX_RE.sub("", title.strip().lower())
    return SLUG_NON_ALNUM_RE.sub(" ", stripped).strip()


def title_similarity(left: str, right: str) -> float:
    """Return normalized similarity ratio in [0.0, 1.0]."""
    norm_l = normalize_title(left)
    norm_r = normalize_title(right)
    if not norm_l or not norm_r:
        return 0.0
    if norm_l == norm_r:
        return 1.0
    return SequenceMatcher(None, norm_l, norm_r).ratio()


def find_near_duplicate(
    candidate_title: str,
    existing_entries: Iterable[tuple[str, str]],
    threshold: float = 0.85,
) -> tuple[str, float] | None:
    """Find the closest matching existing note (note_id, score) above threshold."""
    best_id: str | None = None
    best_score = 0.0
    for note_id, existing_title in existing_entries:
        score = title_similarity(candidate_title, existing_title)
        if score >= threshold and score > best_score:
            best_id = note_id
            best_score = score
    if best_id is None:
        return None
    return best_id, round(best_score, 4)
