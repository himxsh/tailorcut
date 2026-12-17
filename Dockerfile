# Tailorcut scan API: clones public GitHub repos (shallow) and only parses their Python files.
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock README.md LICENSE rules.yaml ./
COPY src ./src
COPY web ./web
RUN uv sync --frozen --no-dev

# Unprivileged user; the scanner only needs a temp dir.
RUN useradd --create-home --uid 10001 app && chown -R app /app
USER app

EXPOSE 8080
CMD ["/app/.venv/bin/tailorcut", "serve", "--host", "0.0.0.0", "--port", "8080"]
