# Sentinel Vision backend (the local build) as a server container.
# One app process with threads, so there is exactly one screening worker (P4-C4 queue rules).
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SENTINEL_DATA=/data
# The image has no models, so the hosted demo stays on simulated results.
ENV SENTINEL_ENGINE=stub
WORKDIR /app
COPY requirements-local.txt .
RUN pip install --no-cache-dir -r requirements-local.txt
COPY sentinel ./sentinel
COPY templates ./templates
COPY static ./static
COPY tests ./tests
COPY run_local.py ./
# Run as a regular user: originals are stored read-only, and root could still write them.
RUN useradd --uid 10001 --create-home sentinel && mkdir -p /data && chown sentinel /data
USER sentinel
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"
CMD ["gunicorn", "--workers", "1", "--threads", "8", "--timeout", "120", "--bind", "0.0.0.0:8000", \
     "--access-logfile", "-", "run_local:app"]
