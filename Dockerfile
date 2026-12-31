FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app

# Create unprivileged application user (AppSec best practice for Azure Container Apps)
RUN groupadd -r appgroup && useradd -r -g appgroup -d /app appuser

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY src/ /app/src/
COPY raw_files/ /app/raw_files/
COPY docs/ /app/docs/
COPY tests/ /app/tests/
COPY pytest.ini /app/pytest.ini
COPY isolated_safe_query/app/safe_query/ /app/isolated_safe_query/app/safe_query/
COPY isolated_safe_query/app/config/ /app/isolated_safe_query/app/config/

RUN mkdir -p /app/data/blob_storage /app/data/state && \
    chown -R appuser:appgroup /app

USER appuser

EXPOSE 8080

HEALTHCHECK --interval=20s --timeout=4s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3)" || exit 1

CMD ["uvicorn", "agentic_kb.interfaces.api:app", "--host", "0.0.0.0", "--port", "8080"]
