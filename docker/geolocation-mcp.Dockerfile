# Geolocation MCP server: local time + weather (Open-Meteo), streamable HTTP on :8001/mcp.
FROM python:3.12.14-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first, so source edits don't bust the dependency layer.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --extra geolocation-mcp

COPY src ./src
RUN uv sync --frozen --no-dev --no-editable --extra geolocation-mcp

# Compose sets `user: ${UID}:${GID}`; this is the fallback for a plain `docker run`.
USER 10001:10001
EXPOSE 8001
CMD ["alaska-geolocation-mcp"]
