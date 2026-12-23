FROM python:3.12-slim

LABEL org.opencontainers.image.source="https://github.com/kreier/curator"
LABEL org.opencontainers.image.description="Curator ingestion & normalization service for kreier/second-brain"
LABEL org.opencontainers.image.licenses="Apache-2.0"

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MEMORY_PATH=/memory \
    CURATOR_PORT=8001

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/
COPY main.py .

EXPOSE 8001

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8001/health')" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001"]
