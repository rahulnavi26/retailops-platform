
FROM python:3.12-slim

# Apply Debian security updates
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

# Python runtime settings
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Application directory
WORKDIR /app

# Create a non-root application user
RUN useradd --create-home --uid 10001 appuser

# Upgrade pip to a security-patched version
RUN python -m pip install --no-cache-dir --upgrade pip==26.3.1

# Install Python dependencies
COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

# Copy application source code
COPY app/ ./app/

# Application permissions
RUN chown -R appuser:appuser /app

USER appuser

# Port is supplied during Docker image build
ARG SERVICE_PORT=8001
ENV SERVICE_PORT=${SERVICE_PORT}

EXPOSE ${SERVICE_PORT}


# Container health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ['SERVICE_PORT'] + '/health/live', timeout=3)"]

CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${SERVICE_PORT}"]
