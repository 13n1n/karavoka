# ---- Stage 1: TypeScript build (tsc + vitest), output shipped as static JS ----
FROM docker.io/node:22-slim AS tsbuild
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY tsconfig.json tsconfig.test.json ./
COPY static/ts static/ts
RUN npm run check && npm run test && npm run build

# ---- Stage 2: runtime (OpenVINO GPU runtime + Python 3.14 + chromium) ----
FROM docker.io/openvino/ubuntu24_runtime@sha256:10c6bdf111559f1022c50e1cce245e33cda9364433fdddfdb1d7f971425a71b0
USER root

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_INSTALL_DIR=/opt/python \
    UV_PYTHON=3.14 \
    KARAVOKA_SERVER__HOST=0.0.0.0 \
    KARAVOKA_SERVER__PORT=8080 \
    KARAVOKA_DATA_DIR=/app/data \
    PATH="/app/.venv/bin:${PATH}"

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg xvfb curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/
# Python 3.14 is not in Ubuntu 24.04; uv provides a standalone build.
RUN uv python install 3.14

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY config.example.yaml ./
COPY src src
COPY --from=tsbuild /build/src/karavoka/static/js src/karavoka/static/js

RUN uv sync --frozen --no-dev --extra browser \
    && python -m playwright install --with-deps chromium \
    && python -c "import urllib.request as u; u.urlretrieve('https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp', '/usr/local/bin/yt-dlp-bootstrap')" \
    && chmod 755 /usr/local/bin/yt-dlp-bootstrap \
    && yt-dlp-bootstrap --version

VOLUME /app/data
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=3).status == 200 else 1)"

CMD ["karavoka"]
