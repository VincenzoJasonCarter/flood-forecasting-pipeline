# Image dashboard (Cloud Run service `flood-dashboard`), dibangun oleh deploy/setup_dashboard.sh
# lewat deploy/dashboard.cloudbuild.yaml. Terpisah dari Dockerfile job: dashboard hanya membaca
# BigQuery, jadi torch dan prophet tidak dipasang (dependensi transitifnya tetap ikut, kecil).
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-cache --no-dev --group dashboard --group serve \
    --no-install-package torch --no-install-package prophet

COPY config/ ./config/
COPY queries/ ./queries/
COPY src/ ./src/

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1

RUN useradd --system --no-create-home --uid 10001 app
USER app

WORKDIR /app/src
# Satu worker (satu pembaca BigQuery latar belakang, satu cache), beberapa thread untuk request
# bersamaan. --timeout 0: Cloud Run sendiri yang membatasi lama request. --no-control-socket: socket
# kontrol gunicorn (>= 25) ditulis di home user, dan user `app` sengaja tanpa home.
CMD exec gunicorn --bind ":${PORT:-8080}" --workers 1 --threads 8 --timeout 0 --no-control-socket \
    dashboard.wsgi:server
