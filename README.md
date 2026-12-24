# Curator

![GitHub License](https://img.shields.io/github/license/kreier/curator)
![GitHub Release](https://img.shields.io/github/v/release/kreier/curator)

Standalone, Dockerized ingestion, normalization, deduplication, and archival service for [`kreier/second-brain`](https://github.com/kreier/second-brain).

This repository holds the separately maintained **Phase 2 — Curator Pipeline & Service** extracted from `kreier/second-brain` so it can be developed, tested, versioned, and published as a multi-architecture container image (`ghcr.io/kreier/curator`, `linux/amd64` and `linux/arm64` for the Tanix TX3 Mini).

## Pipeline Lifecycle

```text
raw/inbox/  ──►  data/normalized/  ──►  processed/<category>/
    │
    └─────────►  raw/archive/  (verbatim, immutable + SHA-256 provenance in SQLite)
```

Supported source formats:
- **Markdown notes & audio transcripts** (`.md`, `.txt`)
- **Email exports** (`.eml`, `.mbox`, `.json`)
- **WhatsApp & Viber chat export logs** (`.txt`)
- **SQLite / database dumps** (`.db`, `.sqlite`, `.sqlite3`, `.sql`, `.json`)

## Repository Structure

```text
.
├── app/
│   ├── config.py          # Environment & vault path configuration
│   ├── db.py              # SQLite schema (sources, raw_items, pipeline_runs)
│   ├── dedup.py           # SHA-256 deduplication & fuzzy title matching
│   ├── frontmatter.py     # YAML parser/renderer/validator (schema_version: 1)
│   ├── main.py            # FastAPI HTTP service (port 8001)
│   ├── parsers.py         # Multi-source parsers
│   └── pipeline.py        # Deterministic RAW -> NORMALIZED -> CURATED runner
├── main.py                # Entrypoint shim
├── Dockerfile             # Multi-arch python:3.12-slim container
├── docker-compose.yml     # Standalone local runtime
├── docker-compose.integration.example.yml
├── INTEGRATION.md         # How kreier/second-brain consumes this repo
├── requirements.txt
├── requirements-dev.txt
└── tests/
    └── test_pipeline.py   # Unit & integration tests
```

## Quick Start

### Docker Compose (standalone)

```bash
cp .env.example .env
mkdir -p data/memory/raw/inbox
docker compose up --build
```

The service listens on `http://localhost:8001` with interactive docs at `http://localhost:8001/docs`.

### Local Python

```bash
pip install -r requirements-dev.txt
MEMORY_PATH=./data/memory uvicorn app.main:app --host 0.0.0.0 --port 8001 --reload
```

### Run Tests

```bash
# With pytest (CI)
pytest --cov=app --cov-report=term-missing

# With stdlib unittest (zero extra deps beyond PyYAML)
python3 -m unittest discover -s tests -v
```

## HTTP API (`:8001`)

Matches [`kreier/second-brain/docs/API.md`](https://github.com/kreier/second-brain/blob/main/docs/API.md):

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Health, version, `schema_version`, upstream link, `/memory` mount check |
| `GET` | `/api/curator/status` | Queue counts (`inbox_items`, `archived_sources`, `curated_notes`), last run, DB totals |
| `POST` | `/api/curator/scan` | Scans `raw/inbox/`, classifies files, records checksums & duplicates |
| `POST` | `/api/curator/process` | Runs the deterministic pipeline (`{"batch_size": 50, "dry_run": false}`) |
| `GET` | `/api/curator/runs` | Recent `pipeline_runs` audit entries |
| `GET` | `/api/curator/sources` | Registered `sources` rows |
| `GET` | `/api/curator/raw-items` | Tracked `raw_items` provenance rows |

## Integration with `kreier/second-brain`

See [INTEGRATION.md](INTEGRATION.md) for the full contract matrix, shared `/memory` volume layout, SQLite schema compatibility, and the `docker-compose.yml` snippet to switch `kreier/second-brain` to `ghcr.io/kreier/curator`.

## License

Apache License 2.0 — see [LICENSE](LICENSE).
