# Space MCP server: the assistant's surroundings, streamable HTTP on :8002/mcp.
FROM python:3.12.14-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    # tiktoken downloads its encoding on first use; bake it into the image so the
    # job works on a read-only filesystem and doesn't depend on that download.
    TIKTOKEN_CACHE_DIR=/opt/tiktoken

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --extra space-mcp

COPY src ./src
RUN uv sync --frozen --no-dev --no-editable --extra space-mcp \
    && python -c "import tiktoken; tiktoken.get_encoding('o200k_base')"

USER 10001:10001
EXPOSE 8002
CMD ["alaska-space-mcp"]
