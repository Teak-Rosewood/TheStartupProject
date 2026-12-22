# The sample worker. Build context: python/   (docker build -f apps/worker/Dockerfile python/)
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages ./packages
COPY apps/worker ./apps/worker
RUN uv sync --frozen --no-dev --no-editable --package tsp-worker-app

FROM python:3.13-slim
# Pillow's text shaping (libraqm, for Devanagari share cards) loads FriBiDi from the system.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libfribidi0 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --no-create-home app
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
# Without a bucket the generated files go here; in AWS the service sets TSP_WORKER_BUCKET.
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 TSP_WORKER_DIR=/tmp/worker-data
USER app
CMD ["tsp-worker", "run"]
