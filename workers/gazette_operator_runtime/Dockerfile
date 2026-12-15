FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    FOUNDRY_RUNTIME_ROOT=/tmp/foundry-runtime \
    FOUNDRY_WORKER_POLL_SECONDS=2 \
    FOUNDRY_POSTGRES_POOL_MAX=4

WORKDIR /app
COPY . /app

RUN python -m pip install --upgrade pip \
    && python -m pip install '.[gazette-worker]' \
    && groupadd --system foundry \
    && useradd --system --gid foundry --home-dir /nonexistent foundry \
    && mkdir -p /tmp/foundry-runtime \
    && chown -R foundry:foundry /tmp/foundry-runtime

USER foundry
EXPOSE 10000

HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:10000/healthz', timeout=2)" || exit 1

CMD ["foundry-gazette-operator"]
