"""FastAPI HTTP service for the standalone Curator container.

Implements the contract defined in kreier/second-brain/docs/API.md (port 8001).
"""

from __future__ import annotations

from fastapi import Body, FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.config import FRONTMATTER_SCHEMA_VERSION, UPSTREAM_REPO, load_settings
from app.pipeline import CuratorPipeline

settings = load_settings()
pipeline = CuratorPipeline(settings)

app = FastAPI(
    title="Second Brain - Curator Service",
    description=(
        "Standalone Dockerized ingestion, normalization, deduplication, "
        "and archival service exported from kreier/second-brain."
    ),
    version=settings.version,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ProcessRequest(BaseModel):
    batch_size: int = Field(default=50, ge=1, le=1000)
    dry_run: bool = False


@app.get("/health")
def health() -> dict[str, object]:
    return {
        "status": "ok",
        "service": settings.service_name,
        "version": settings.version,
        "schema_version": FRONTMATTER_SCHEMA_VERSION,
        "upstream_repo": UPSTREAM_REPO,
        "memory_mounted": settings.memory_path.exists(),
    }


@app.get("/api/curator/status")
def status() -> dict[str, object]:
    return pipeline.status()


@app.post("/api/curator/scan")
def trigger_scan() -> dict[str, object]:
    return pipeline.scan()


@app.post("/api/curator/process")
def process_batch(payload: ProcessRequest = Body(default_factory=ProcessRequest)) -> dict[str, object]:
    result = pipeline.process(batch_size=payload.batch_size, dry_run=payload.dry_run)
    return result.to_dict()


@app.get("/api/curator/runs")
def list_runs(limit: int = Query(default=20, ge=1, le=200)) -> dict[str, object]:
    runs = pipeline.db.list_runs(limit=limit)
    return {"runs": runs, "count": len(runs)}


@app.get("/api/curator/sources")
def list_sources() -> dict[str, object]:
    sources = pipeline.db.list_sources()
    return {"sources": sources, "count": len(sources)}


@app.get("/api/curator/raw-items")
def list_raw_items(limit: int = Query(default=100, ge=1, le=500)) -> dict[str, object]:
    items = pipeline.db.list_raw_items(limit=limit)
    return {"items": items, "count": len(items)}
