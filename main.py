"""Entrypoint shim matching kreier/second-brain/curator/main.py."""

from app.config import load_settings
from app.main import app

__all__ = ["app"]

if __name__ == "__main__":
    import uvicorn

    cfg = load_settings()
    uvicorn.run(app, host=cfg.host, port=cfg.port)
