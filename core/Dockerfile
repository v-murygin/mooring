FROM python:3.13-slim
WORKDIR /app

RUN pip install --no-cache-dir uv==0.12.23
COPY core/pyproject.toml core/uv.lock ./
RUN uv sync --frozen --no-dev

COPY core/wm_core wm_core
COPY db/schema.sql schema.sql
# The open bind and the schema path travel in the image, never in a Coolify variable: the
# server binds loopback by default, and one lost variable would make the proxy unable to
# reach /api/* at all.
ENV WM_SCHEMA_PATH=/app/schema.sql WM_CORE_HOST=0.0.0.0 PATH=/app/.venv/bin:$PATH

RUN adduser --disabled-password --gecos "" appuser \
    && chown -R appuser /app
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('WM_CORE_PORT', '8000') + '/api/health', timeout=4)"]
CMD ["python", "-m", "wm_core.main"]
