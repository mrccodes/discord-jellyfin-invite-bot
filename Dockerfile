# syntax=docker/dockerfile:1

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY src ./src

# Install locked runtime dependencies into a self-contained venv, build the
# wheel, and install the application into that venv (deps are already present).
RUN uv sync --frozen --no-dev --no-install-project
RUN uv build --wheel --out-dir /app/dist
RUN uv pip install --no-deps --python /app/.venv/bin/python /app/dist/*.whl

FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"

RUN groupadd --gid 568 usherr \
    && useradd --uid 568 --gid 568 --no-create-home --shell /usr/sbin/nologin usherr \
    && mkdir -p /data \
    && chown 568:568 /data

WORKDIR /app

# The venv already contains locked dependencies plus the installed usherr wheel.
COPY --from=builder /app/.venv /app/.venv

USER 568:568

VOLUME ["/data"]

ENTRYPOINT ["usherr"]
