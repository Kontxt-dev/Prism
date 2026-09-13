FROM python:3.12-slim AS base

WORKDIR /app

RUN apt-get update
RUN apt-get install -y --no-install-recommends gcc libpq-dev git
RUN rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM base AS test

COPY requirements-dev.txt .
RUN pip install --no-cache-dir -r requirements-dev.txt

COPY alembic.ini .
COPY alembic ./alembic

FROM base AS production

COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app
COPY entrypoint.sh .
COPY worker-entrypoint.sh .
COPY ingest-worker-entrypoint.sh .
COPY eval-worker-entrypoint.sh .
RUN sed -i 's/\r$//' entrypoint.sh
RUN chmod +x entrypoint.sh
RUN sed -i 's/\r$//' worker-entrypoint.sh
RUN chmod +x worker-entrypoint.sh
RUN sed -i 's/\r$//' ingest-worker-entrypoint.sh
RUN chmod +x ingest-worker-entrypoint.sh
RUN sed -i 's/\r$//' eval-worker-entrypoint.sh
RUN chmod +x eval-worker-entrypoint.sh

# Pre-download embedding model so index-worker never blocks on HF Hub mid-job.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding(model_name='jinaai/jina-embeddings-v2-base-code')"

EXPOSE 8000

CMD ["./entrypoint.sh"]
