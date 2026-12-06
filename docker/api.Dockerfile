FROM python:3.12-alpine

ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/api

WORKDIR /app
COPY api/ /app/api/
RUN pip install --no-cache-dir --index-url "$PIP_INDEX_URL" -r /app/api/requirements.lock \
    && mkdir -p /data \
    && chown nobody:nobody /data

USER nobody
CMD ["python", "-m", "uvicorn", "api.entrypoint:app", "--host", "0.0.0.0", "--port", "8000"]
