FROM python:3.12-slim

WORKDIR /app

# git is for the worker clone. remediate shells out to `claude` on PATH.
# The CLI is not installed in this image; the API process does not call it.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 appuser

COPY --chown=appuser:appuser . .
USER appuser

CMD uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}
