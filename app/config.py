"""Runtime configuration for the Curator service."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from app import __version__

SERVICE_NAME = "curator"
UPSTREAM_REPO = "https://github.com/kreier/second-brain"
FRONTMATTER_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class Settings:
    """Configuration loaded from environment variables."""

    memory_path: Path
    sqlite_db_name: str = "second_brain.db"
    service_name: str = SERVICE_NAME
    version: str = __version__
    host: str = "0.0.0.0"
    port: int = 8001
    default_batch_size: int = 50
    similarity_threshold: float = 0.85

    @property
    def inbox_path(self) -> Path:
        return self.memory_path / "raw" / "inbox"

    @property
    def archive_path(self) -> Path:
        return self.memory_path / "raw" / "archive"

    @property
    def normalized_path(self) -> Path:
        return self.memory_path / "data" / "normalized"

    @property
    def processed_path(self) -> Path:
        return self.memory_path / "processed"

    @property
    def moc_path(self) -> Path:
        return self.memory_path / "moc"

    @property
    def db_path(self) -> Path:
        return self.memory_path / self.sqlite_db_name

    def ensure_directories(self) -> None:
        """Create required vault directories if they do not exist."""
        for directory in (
            self.inbox_path,
            self.archive_path,
            self.normalized_path,
            self.processed_path,
            self.processed_path / "logs",
            self.processed_path / "topics",
            self.processed_path / "projects",
            self.processed_path / "ideas",
            self.processed_path / "travel",
            self.moc_path,
        ):
            directory.mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    """Build Settings from the current process environment."""
    return Settings(
        memory_path=Path(os.getenv("MEMORY_PATH", "/memory")),
        sqlite_db_name=os.getenv("SQLITE_DB", "second_brain.db"),
        host=os.getenv("CURATOR_HOST", "0.0.0.0"),
        port=int(os.getenv("CURATOR_PORT", "8001")),
        default_batch_size=int(os.getenv("CURATOR_BATCH_SIZE", "50")),
        similarity_threshold=float(os.getenv("CURATOR_SIMILARITY_THRESHOLD", "0.85")),
    )
