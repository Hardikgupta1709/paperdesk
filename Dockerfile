FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATABASE_PATH=/data/paperdesk.sqlite3
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
COPY requirements-api.txt requirements-cloud.txt ./
RUN pip install --no-cache-dir -r requirements-api.txt -r requirements-cloud.txt
COPY server.py main.py ./
COPY src ./src
COPY frontend ./frontend
RUN groupadd -r paperdesk && useradd -r -g paperdesk paperdesk && mkdir -p /data && chown paperdesk:paperdesk /data
USER paperdesk
EXPOSE 8000
# Persistent storage is mounted at /data by Compose or the hosting platform.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD ["python","-c","import urllib.request; urllib.request.urlopen('http://localhost:8000/api/health',timeout=4)"]
CMD ["python","-m","uvicorn","server:create_app","--factory","--host","0.0.0.0","--port","8000"]
