# Integration with `kreier/second-brain`

This document defines the contract between this standalone repository (`kreier/curator`) and the upstream platform repository ([`kreier/second-brain`](https://github.com/kreier/second-brain)).

## Upstream Contract Pin

| Contract | Upstream Source | Current Pin |
|---|---|---|
| HTTP API & Port | `docs/API.md` | Port `8001`, `/health`, `/api/curator/{status,scan,process}` |
| Vault & SQLite Schema | `docs/DATA_MODEL.md` | `second_brain.db` (`sources`, `raw_items`, `pipeline_runs`) |
| Frontmatter Schema | `frontmatter.md` | `schema_version: 1` (`log`, `fact`, `project`, `idea`, `travel`) |
| Phase Specification | `docs/phases/phase-02-curator.md` | Phase 2 — Curator Pipeline & Service |
| Container Network | `docker-compose.yml` | Service name `curator`, network `second-brain-net`, mount `/memory` |
| Nginx Reverse Proxy | `web/nginx.conf` | Proxies `/api/curator/` -> `http://curator:8001/api/curator/` |

## Shared Volume Layout (`/memory`)

Both `kreier/curator` and `kreier/second-brain` services mount the same host path to `/memory`:

```text
/memory/
├── second_brain.db        # Shared SQLite database (sources, raw_items, pipeline_runs, ...)
├── raw/
│   ├── inbox/             # Incoming files scanned by curator
│   └── archive/           # Immutable source files moved verbatim after curation
├── data/
│   └── normalized/        # Intermediate JSON records linked to raw_id
├── processed/
│   ├── logs/              # Immutable (type: log)
│   ├── topics/            # Immutable (type: fact)
│   ├── projects/          # Mutable   (type: project)
│   ├── ideas/             # Mutable   (type: idea)
│   └── travel/            # Mutable   (type: travel)
└── moc/                   # Maps of Content
```

## Switching `kreier/second-brain` to This Container

In `kreier/second-brain/docker-compose.yml`, replace the local `build: ./curator` block with the snippet from [`docker-compose.integration.example.yml`](docker-compose.integration.example.yml):

```yaml
  curator:
    image: ghcr.io/kreier/curator:latest
    container_name: second-brain-curator
    restart: unless-stopped
    ports:
      - "8001:8001"
    environment:
      - MEMORY_PATH=/memory
      - SQLITE_DB=${SQLITE_DB:-second_brain.db}
    volumes:
      - ${MEMORY_PATH:-./data/memory}:/memory
    networks:
      - second-brain-net
```

For reproducible deployments on the Tanix TX3 Mini (`linux/arm64`), pin a semantic release tag such as `ghcr.io/kreier/curator:v0.1.0` instead of `:latest`.

## Alternative: Local Git Submodule / Build Context

If developing both repositories side by side before pushing an image:

```yaml
  curator:
    build:
      context: ../curator
      dockerfile: Dockerfile
    ...
```

## Keeping the Contract in Sync

When changing any of the following in `kreier/second-brain`, mirror the change here and bump the version:
1. `frontmatter.md` schema version or required fields → update `app/frontmatter.py` and `FRONTMATTER_SCHEMA_VERSION` in `app/config.py`.
2. `docs/DATA_MODEL.md` tables (`sources`, `raw_items`, `pipeline_runs`) → update `SCHEMA_SQL` in `app/db.py`.
3. `docs/API.md` endpoints → update `app/main.py`.
