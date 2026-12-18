# Browser render worker (docs/modules/crawl.md). Build context: python/
#   docker build -f ../docker/crawl-render/Dockerfile python/        (linux/arm64 for Graviton Fargate)
# Built nightly by .github/workflows/live.yml, which renders a real page inside it. Crawl4AI and
# Playwright come from python/uv.lock; `playwright install` fetches the Chromium build that the
# locked Playwright version pins, so a lock change is the only thing that moves the browser.
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages ./packages
COPY apps ./apps
RUN uv sync --frozen --no-dev --no-editable --package tsp-crawl --extra browser

FROM python:3.13-slim
RUN useradd --system --uid 10001 --create-home app
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/opt/browsers
# Chromium and its system libraries. The worker holds no database access and no AWS permissions.
# Playwright's bundled Node needs libatomic1 to run at all (from Playwright 1.66), and the slim
# image leaves it out, so install it before `playwright install` can add the rest.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/* \
    && playwright install --with-deps chromium && chmod -R a+rX /opt/browsers
USER app
CMD ["python", "-m", "tsp.crawl.render_worker"]
