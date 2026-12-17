FROM ghcr.io/astral-sh/uv:python3.11-bookworm-slim@sha256:4f5d923c9dcea037f57bda425dd209f3ec643da2f0b74227f68d09dab0b3bb36

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    FOUNDRY_API_HOST=0.0.0.0 \
    FOUNDRY_API_PORT=8080 \
    FOUNDRY_DATA_DIR=/var/lib/tessellatum-foundry

WORKDIR /app
COPY . /app
RUN python -m pip install --upgrade pip \
    && python -m pip install '.[shapely]' \
    && groupadd --system foundry \
    && useradd --system --gid foundry --home-dir /nonexistent foundry \
    && mkdir -p /var/lib/tessellatum-foundry \
    && chown -R foundry:foundry /var/lib/tessellatum-foundry

USER foundry
EXPOSE 8080
VOLUME ["/var/lib/tessellatum-foundry"]

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)" || exit 1

CMD ["foundry-network-route-api"]
