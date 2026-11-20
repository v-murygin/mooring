# Build context is the repo root. React needs a Node toolchain to build, so the
# image has two stages: the web build, then the Python runtime.
FROM node:22-alpine AS web
WORKDIR /w
COPY panel/web/package.json panel/web/package-lock.json ./
RUN npm ci
COPY panel/web .
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
RUN pip install --no-cache-dir uv==0.12.23
COPY panel/pyproject.toml panel/uv.lock ./
RUN uv sync --frozen --no-dev
ENV PATH="/app/.venv/bin:$PATH"
COPY panel/wm_panel wm_panel
COPY --from=web /w/dist web/dist
RUN adduser --disabled-password --gecos "" appuser && chown -R appuser /app
USER appuser
EXPOSE 8080 8001
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('WM_PANEL_PORT', '8080') + '/healthz', timeout=4)"]
CMD ["python", "-m", "wm_panel.main"]
