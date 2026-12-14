# Production image for the FastAPI API and the queue worker (same image, different command).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first (pinned by requirements.lock) for layer caching.
COPY pyproject.toml requirements.lock ./
COPY app ./app
RUN pip install -c requirements.lock ".[ai]"

COPY alembic ./alembic
COPY alembic.ini docker-entrypoint.sh ./
RUN chmod 0755 docker-entrypoint.sh \
    && useradd --create-home --uid 10001 appuser

USER appuser
ENV APP_ENV=production \
    PORT=8000
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT', '8000'))"

ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["api"]
