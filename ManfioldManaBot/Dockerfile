# ManaBot: trading loop + dashboard in one container.
# NOTE: written but not built on the development machine (Docker is not installed there).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    MANABOT_DATA_DIR=/data \
    MANABOT_SERVER__HOST=0.0.0.0 \
    MANABOT_SERVER__PORT=8787

# Run as an unprivileged user; /data holds the database, logs and the dashboard token.
RUN useradd --create-home --uid 10001 manabot \
    && mkdir /data \
    && chown manabot:manabot /data

WORKDIR /app
COPY pyproject.toml ./
COPY manabot ./manabot
RUN pip install .

USER manabot
VOLUME ["/data"]
EXPOSE 8787

HEALTHCHECK --interval=60s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/api/health', timeout=4)" || exit 1

# Secrets come from the environment at run time (see docker-compose.yml); none are baked in.
CMD ["manabot", "run"]
