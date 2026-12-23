# Atlas – Media Channel Discovery (V1). One image, two services (api + scheduler) in docker-compose.yml.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 TZ=Asia/Kolkata
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
# data/ (DuckDB, bronze, silver, state, logs) lives on a volume, never inside the image; .env is passed at run time
RUN mkdir -p /app/data && useradd -m atlas && chown -R atlas /app
USER atlas

EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health/live')" || exit 1
CMD ["python", "-m", "uvicorn", "api.server:app", "--host", "0.0.0.0", "--port", "8000"]
