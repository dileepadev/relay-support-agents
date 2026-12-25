# syntax=docker/dockerfile:1
# One image for the agent API and the MCP server: two ECS services run it with different
# commands (design §7.6). Build it with `make image`; scan it with `make scan-image`.
# Base images are pinned by digest: update the tag and the digest together.

FROM ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 AS uv

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
# Dependencies first, from the lock file only, so code changes reuse this layer.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md LICENSE ./
COPY src ./src
# The project stays an editable install: the policy files are found next to `src/`.
RUN uv sync --locked --no-dev

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
RUN groupadd --system --gid 10001 relay \
    && useradd --system --uid 10001 --gid relay --no-create-home --shell /usr/sbin/nologin relay
WORKDIR /app
# Root owns the code; the app user can read it but not change it.
COPY --from=build /app/.venv ./.venv
COPY --from=build /app/src ./src
COPY policies ./policies
COPY config ./config
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HEALTH_PORT=8000
USER 10001:10001
EXPOSE 8000 8001
# A TCP check on the service's own port: 8000 for the API, 8001 for the MCP server.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import os, socket; socket.create_connection(('127.0.0.1', int(os.environ['HEALTH_PORT'])), 3).close()"]
# The agent API. The MCP service runs `python -m relay_support_agents.mcp_server`.
CMD ["python", "-m", "relay_support_agents.api"]
