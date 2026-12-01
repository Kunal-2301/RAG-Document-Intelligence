# DocuMind AI — API + worker image (CPU). Same image runs uvicorn or celery (see docker-compose.yml).
FROM python:3.13-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    MODEL_CACHE_DIR=/data/models STORAGE_LOCAL_PATH=/data/storage
# Tesseract for OCR of scanned PDFs and images
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng curl \
 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.5.11 /uv /usr/local/bin/uv
WORKDIR /app

FROM base AS deps
COPY pyproject.toml ./
RUN mkdir app && touch app/__init__.py \
 && uv venv /opt/venv && VIRTUAL_ENV=/opt/venv uv pip install --python /opt/venv/bin/python . \
 && rm -rf app

FROM base AS runtime
ARG PRELOAD_MODELS=0
ENV PATH="/opt/venv/bin:$PATH"
COPY --from=deps /opt/venv /opt/venv
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./
RUN useradd --create-home --uid 10001 documind && mkdir -p /data && chown -R documind /data /app
USER documind
# Optionally bake the ~150 MB ONNX models into the image (otherwise downloaded on first use into /data/models)
RUN if [ "$PRELOAD_MODELS" = "1" ]; then python -c "from app.ai.embeddings.providers import get_embedder; from app.ai.reranking.reranker import get_reranker; get_embedder('fastembed','BAAI/bge-small-en-v1.5',384).embed_query('warmup'); get_reranker('fastembed')"; fi
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
