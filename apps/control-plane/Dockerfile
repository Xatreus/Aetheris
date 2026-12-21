FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS base
# Apply upstream Debian security fixes to the pinned slim image before building either stage.
RUN --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install --only-upgrade -y \
    --no-install-recommends libc6 libc-bin libssl3t64 openssl openssl-provider-legacy libzstd1 \
    login.defs passwd
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH" PYTHONPATH=/app/src
WORKDIR /app
FROM base AS build
COPY pyproject.toml uv.lock ./
RUN python -m pip install --no-cache-dir uv==0.13.15 && uv sync --frozen --no-dev --no-install-project --no-python-downloads
FROM base
COPY --from=build /app/.venv ./.venv
COPY src ./src
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn","sightline.main:app","--host","0.0.0.0","--port","8000","--no-access-log"]
