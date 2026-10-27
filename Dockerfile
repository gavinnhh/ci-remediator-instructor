FROM python:3.12-slim

WORKDIR /app

# git and curl are for the worker: clone, and the Claude Code installer.
# make runs the target repo's own build and test targets in validate.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git curl ca-certificates make \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 appuser

USER appuser
# Installed as appuser. claude refuses --dangerously-skip-permissions as root.
RUN curl -fsSL https://claude.ai/install.sh | bash
ENV PATH=/home/appuser/.local/bin:$PATH

COPY --chown=appuser:appuser . .

CMD uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}
